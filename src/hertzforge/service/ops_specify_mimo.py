"""The Specify workspace for tests on several shakers: a reference matrix from measured
cross-spectral matrices or from levels alone, the same in table coordinates, field gauges mapped
to lab control points through mode shapes, and the lab test previewed.

The mathematics is `core.reference_matrix`, `core.table_coordinates` and `core.field_to_lab`. This
module reads the project's objects into it, records each step (`ops_environment.step_of`), turns
what it reports into findings (`core.specify_findings`) in the step's quality, and marks the
results: simulated when any source is, and a model's prediction where one was used.

A choice that goes past a rule (a level over the annex's 3 dB cap, a motion the sensors resolve poorly, a
band checked in part, cross terms that are only approximate) is made by a param, and allowed only
when a person has accepted it by name in the derivation (`_accepted`)."""

from __future__ import annotations

import copy
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, NamedTuple

import numpy as np

from hertzforge.core import field_to_lab as ftl
from hertzforge.core import fingerprint
from hertzforge.core import reference_matrix as rm
from hertzforge.core import table_coordinates as tc
from hertzforge.core.acts import PERSON
from hertzforge.core.compliance import rms
from hertzforge.core.component_map import REACHED_WORDS, ComponentMap
from hertzforge.core.component_reference import coherence
from hertzforge.core.data import parse_dof
from hertzforge.core.decibels import db_ratio
from hertzforge.core.derivation import (
    DerivationRecord,
    acceptance_of,
    being_replayed,
    rests_on_simulated,
    stale_product,
    units_of,
)
from hertzforge.core.environment import (
    EXPANDED,
    INHERITED,
    PREDICTED,
    REACHED,
    ROUTE_MARKS,
    content_hash,
    how_mapped,
    mapped_is,
    marks_of,
    routes_said,
    stated_label,
)
from hertzforge.core.event_lineage import current_matrices, events_of, field_events_of
from hertzforge.core.fatigue import CAP, exaggeration
from hertzforge.core.progress import Ticker
from hertzforge.core.ranges import digits, hertz, lasting, low_to_high
from hertzforge.core.reference_range import under_the_range
from hertzforge.core.shaker import ShakerRating
from hertzforge.core.specify_findings import (
    KINDS,
    NAMED,
    FindingName,
    SpecifyFinding,
    first_few,
    key_of,
)
from hertzforge.core.tone_readout import density_label
from hertzforge.core.wording import (
    NOT_WHERE_NO_GAUGE,
    RIGID_MISFIT,
    Needs,
    agreeing,
    count_of,
    few_said,
)
from hertzforge.units import pretty_unit, si_factor

from . import acting, band_ends, stated_band, station_limits, typed_units
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .made_names import after, of_several
from .op_progress import hook, ticker
from .ops_environment import INSIDE, ORIGIN, choice_of, step_of
from .ops_specify import listed_sources, unlisted
from .ops_specify_random import stated_for_many
from .parsing import parse_numbers
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .stated_terms import alone, applied, cannot_apply, unequal
from .whole_steps import all_whole

STANDARD = 'MIL-STD-810H with Change 1 (2022), Method 527.2, Annex E'
OUTLINE = f'{STANDARD}, VSD Method I'
INDEPENDENT = f'{STANDARD}, paragraph 4.5.5.1'
#: where the buzz test's use for cross terms is described
BUZZ = ('Cross terms from the coherence and phase of the system identification or buzz test, as '
        'described in Schultz and Nelson (2022), Techniques for Modifying MIMO Random Vibration '
        'Specifications, IMAC XL, SAND2021-12857C')
#: where the damage-weighted sum's factor is described; the sum is not that paper's method
TIME_FACTOR = ('The time factor (T_e / T)^(2/b) on a whole matrix, as described in Aimé et al. (2024), '
               'Multiaxial test-tailored vibration specifications: process overview, ISMA 2024, '
               '747-758')
PROPOSAL = 'this project\'s own proposal, not standard practice'

#: what the leave-one-out check is worth, as it was measured on one structure, simulated, with
#: exact shapes and no noise. Quoted whole wherever the check is offered: no one of the three
#: stands for the others
CHECK_LIMITS = (
    'The check does not rank layouts within a band (rank correlation -0.34 to 0.35).',
    ('It is not a bound: true error exceeded left-out error in 23 percent of 120 random '
    'layout-bands.'),
    ('False passes at 3 dB with eight random points: rms rule 5 of 60 by point, 16 of 82 by '
    'channel; every-gauge rule 0 of 35.'))
MEASURED_ON = 'Measured on one simulated structure, with exact shapes and no noise:'

SIDE_FILE = ('A limited motion is held in the test only when the setup asks for it. Its ceiling is '
             'written in a side file beside the reference, which MIMO Random reads. Switch it on '
             'there, under Limits on Combinations of Controls. It is off until then.')
ONE_READER = ('Only the random module for several shakers reads a response transformation today; '
              'the sine, shock, replication and mixed modules for several shakers do not.')

#: the order that works when the control points are not where the gauges were, and why
MAP_FIRST = ('map each measured matrix to the control points first (Map Field to Control Points), '
             'then run Derive Reference Matrix on the mapped ones')
WHY_FIRST = ('A derived reference has had pairs set to zero and its levels changed channel by '
             'channel, so it is no longer a motion the mode shapes can make: the leave-one-out '
             'check then fails for that and not for the model')
#: what stands before a mapping's leave-one-out check in the comment of what rests on it
CHECKED = 'leave-one-out check: '

#: the unit each quantity's matrix is worked in, and the pairs above which a map is drawn too
UNITS = {'acceleration': 'g', 'velocity': 'm/s', 'displacement': 'm', 'force': 'N'}
MANY_PAIRS = 12
SIMULATED = 'SIMULATED: made from simulated data, not from a measurement alone'
#: modes under this are taken as rigid-body modes, in Hz: a solver's zero is not zero. This
#: project's own
RIGID_BELOW = 1.0
#: the most candidate points a choice is made from. This project's own
MOST_CANDIDATES = 4000

FREQUENCY = v.axis('Frequency', 'Hz', 'log')

SOURCE = Param('source', 'Cross-spectral matrix', 'enum', options_from='objects:psd')
#: the first of several, which the events to combine may give in its place
FIRST = replace(SOURCE, default='', required_when='no events are combined')
MORE = Param('more', 'With (blank: the first alone)', 'string', default='')
QUANTITY = Param('quantity', 'Quantity', 'enum', default='acceleration',
                 options=tuple(Option(q, q.capitalize()) for q in UNITS))
WEIGHTS = Param('weights', 'Weights, one per matrix (blank: the event\'s)', 'string', default='')
ADDERS = Param('adders', 'Uncertainty, one per matrix [dB] (blank: the event\'s)', 'string',
               default='', reads=typed_units.IN_DB)
EVENTS = Param('events', 'Events, one per matrix, with the time in service [s] ("Cruise: 600; '
               'Climb: 60"; blank: the environment\'s)', 'string', default='', reads=(
                   'a bare time is in s, whatever the project displays; or type the unit, '
                   '"Cruise: 10 min; Climb: 60 s"'))
AVERAGES = Param('averages', 'Independent averages, one per matrix (blank: as stored)',
                 'string', default='',
                 required_when='a matrix does not say how many averages it is worth')
LOW = Param('low', 'From (0: the lowest stated at Screen, else the first line)', 'number', default=0.0, min=0.0, unit='Hz')
HIGH = Param('high', 'To (0: the last line)', 'number', default=0.0, min=0.0, unit='Hz')
EXPONENT = Param('exponent', 'Fatigue exponent, on the rms (the annex: 7)', 'number', min=1.0,
                 max=50.0, step=0.5)
SERVICE = Param('service_seconds', 'Time in service (0: what the environment records)',
                'number', default=0.0, unit='s', min=0.0)
TEST = Param('test_seconds', 'Time on test', 'number', unit='s', min=0.0, required_when=(
    'the annex\'s method is used: there is no default, and 0 is refused'))
MARGIN = Param('margin_db', 'Margin', 'number', unit='dB', min=0.0, max=30.0, step=0.5)
#: the annex's cap, on its time-weighted average alone
LIFT = Param('lift_cap', 'Go past the 3 dB cap, as accepted', 'boolean', default=False,
             shown_with=('combine_by', '', 'annex'))
#: the sum's own, a figure and not a default: a step without it was held at 3 dB (`_hold_rule`)
HOLD = Param('hold_db', 'Hold at this many dB above the highest measured level (blank: not held; the '
             'annex\'s own cap: 3)', 'number', default=None, unit='dB', min=0.0, step=0.5,
             shown_with=('combine_by', 'damage_weighted'))
#: nothing is preselected: the choice changes the level, and it is only asked where there are events
#: to combine
COMBINE_BY = Param('combine_by', 'Records combined by', 'enum', default='', options=(
    Option('', 'Not chosen: records of one event are averaged'),
    Option('annex', 'Time-weighted average (MIL-STD-810H Method 527.2 Annex E)'),
    Option('damage_weighted', 'Damage-Weighted Sum of the Records (not the annex)')),
    required_when='the matrices are of more than one event',
    suggest='project.suggest_combination')
CONFIDENCE = Param('coherence_confidence', 'Coherence kept above noise at (0: keep all)',
                   'number', default=rm.COHERENCE_CONFIDENCE, min=0.0, max=0.999, step=0.01)
FLOOR = Param('coherence_floor', 'Coherence kept above (the annex: 0.2)', 'number', default=0.0,
              min=0.0, max=0.99, step=0.05)
COMBINE_EVENTS = Param(
    'combine_events', 'Combine these events of the environment (one to a line; blank: only the '
    'matrices named)', 'string', default='', multiline=True, suggest='project.suggest_events')
CROSS_BANDS = Param('cross_bands', 'Cross terms only in (Hz: "20-100, 200-500"; blank: all)',
                    'string', default='')
REPAIR = Param('repair', 'Repair', 'enum', default='reduced', options=(
    Option('reduced', 'Reduce every cross term (the annex)'),
    Option('nearest', 'Nearest realizable matrix (not the annex)')))
STATISTIC = Param('statistic', 'Limit', 'enum', default='tolerance', options=(
    Option('tolerance', 'Tolerance limit'), Option('distribution_free', 'Distribution-free'),
    Option('mean_k', 'Mean plus k sigma'), Option('envelope', 'Envelope')))
COVERAGE = Param('coverage', 'Coverage', 'number', default=0.95, min=0.5, max=0.999, step=0.01,
                 shown_with=('statistic', 'tolerance', 'distribution_free'))
LIMIT_CONFIDENCE = Param('confidence', 'Confidence', 'number', default=0.5, min=0.5, max=0.999,
                         step=0.05, shown_with=('statistic', 'tolerance', 'distribution_free'))
K = Param('k', 'k', 'number', default=2.0, min=0.0, max=20.0, step=0.1,
          shown_with=('statistic', 'mean_k'))
SIGMA = Param('sigma_db', 'Std. dev. stated (0: from the records)', 'number', default=0.0,
              unit='dB', min=0.0, max=30.0, step=0.5,
              required_when='a tolerance limit rests on one record',
              shown_with=('statistic', 'tolerance', 'mean_k'))
_CROSS_RULES = (CONFIDENCE, FLOOR, CROSS_BANDS, REPAIR)
_LIMIT = (STATISTIC, COVERAGE, LIMIT_CONFIDENCE, K, SIGMA)
_READ = (FIRST, MORE, QUANTITY, WEIGHTS, ADDERS, AVERAGES, LOW, HIGH)


# ---- reading the project -------------------------------------------------------------------


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.split('\n') if line.strip()]


def _sources(project: Any, params: Mapping[str, Any]) -> list[str]:
    """The matrices named, the first and those with it, each a set of PSDs and named once."""
    names = [*filter(None, [params['source']]), *_lines(params['more'])]
    if not names:
        raise refused('Name a cross-spectral matrix'
                      + (', or the events to combine' if 'combine_events' in params else ''),
                      detail=of_param('source'))
    for name in names:
        if name not in project:
            raise refused(f'the project has no object {name!r}')
        if type(project[name]).__name__ != 'Psd':
            raise refused(f'{name} is not a cross-spectral matrix')
    if len(set(names)) != len(names):
        raise refused('a matrix is named twice')
    return names


def _named_once(names: Sequence[str]) -> list[str]:
    """The names, refused where one is there twice."""
    twice = [name for name in dict.fromkeys(names) if names.count(name) > 1]
    if twice:
        raise refused(f'{", ".join(twice)} is named twice')
    return list(names)


#: what a step fills in where the form left it blank, from the environment's events and sources
_FILLED = ('source', 'more', 'weights', 'events', 'service_seconds', 'adders')


def _as_first_given(project: Any, params: Resolved, op_id: str) -> Resolved:
    """The params of a step done again as its form was first given them: what the program filled in
    then (`_FILLED`), and the form of the step only repeats, is blank once more, so that it is worked
    out from the environment as it is now and recorded as nobody's choice. The matrices are, where
    the events to combine name them."""
    record = project[params['derivation']] if params.get('derivation') else None
    if record is None or being_replayed() is not None or acting.agent() is not None:
        return params
    blank = {p.name: p.default for p in _params_of(op_id)}
    out: dict[str, Any] = {}
    for step in reversed(record.steps):
        if step['operation'] != op_id:
            continue
        for key in _FILLED:
            if key in ('source', 'more') and not str(params.get('combine_events') or '').strip():
                continue
            if key in params.given and key not in out and params[key] == step['params'].get(key) \
                    and params[key] != blank[key] and step['chosen'].get(key, {}).get('by') == 'default':
                out[key] = blank[key]
    return Resolved({**params, **out}, params.given - set(out))


def _params_of(op_id: str) -> Sequence[Param]:
    return next(op.params for op in OPERATIONS if op.id == op_id)


def _with_events(project: Any, params: Resolved) -> tuple[Resolved, list[str]]:
    """The params with the matrices of the events to combine named beside those typed, so that the
    step names what it read and a replay reads the same: each event's own current ones, by what they
    were made from, whichever derivation made them; and what is said of it. One typed that such an
    event's work went on from is left out, and said."""
    asked = _lines(str(params.get('combine_events') or '').replace(';', '\n'))
    if not asked or being_replayed() is not None:
        return params, []
    called, life, _record = _life_of(project, params['derivation'])
    if life is None:
        raise refused('The events to combine are those of a derivation\'s environment; run this as '
                      'a step of one')
    events = {_plain(event['name']): event['name'] for event in life.events}
    unknown = [each for each in asked if _plain(each) not in events]
    if unknown:
        raise refused(f'{called} has no event {" or ".join(map(repr, unknown))}; its events are '
                      f'{", ".join(events)}')
    typed = [*filter(None, [params['source']]), *_lines(params['more'])]
    names, said, points = [], [], {}
    for event in dict.fromkeys(events[_plain(each)] for each in asked):
        held = [each.name for each in current_matrices(project, called, event)]
        if not held:
            raise refused(f'{event} has no current matrix to combine: reduce its records to '
                          'cross-spectral matrices, and map them to the control points, first')
        for name in held:
            at = tuple(sorted(set(_in_region(project, params, name)[0].response_dof)))
            points.setdefault(at, []).append(name)
        names += held
        said.append(f'{event}: {", ".join(held)}')
        said += [f'{name} was named and is left out: {event} went on from it to {", ".join(held)}'
                 for name in typed if name in project and name not in held
                 and events_of(project, called, name, event) == {event}]
    if len(points) > 1:
        raise refused('The matrices of these events are not all at the same points: ' + '; '.join(
            f'{", ".join(held)} at {first_few(list(dofs))}' for dofs, held in points.items())
            + '. Map those at the gauges to the control points first, or name the matrices one by '
              'one', detail=of_param('source', 'more'))
    left = {line.split(' was named', 1)[0] for line in said if ' was named and is left out' in line}
    names = list(dict.fromkeys([*names, *(each for each in typed if each not in left)]))
    return Resolved({**params, 'source': names[0], 'more': '\n'.join(names[1:])},
                    params.given - {'source', 'more'}), said


def suggest_events(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """The events a reference may combine, for a form's values: every event of the derivation's
    environment with a current matrix, a line each, and in `events` what each holds. Nothing is
    applied."""
    name = str(params.get('derivation') or '')
    if name not in project:
        raise refused('Name the derivation first: the events are those of its environment.',
                      detail=of_param('derivation'))
    called, life, _record = _life_of(project, name)
    if life is None:
        raise refused(f'the environment of {name} is not in the project')
    events = []
    for event in life.events:
        held = current_matrices(project, called, event['name'])
        events.append({'event': event['name'],
                       'seconds': float(event['duration_s'] * event['occurrences']),
                       'matrices': [each.name for each in held],
                       'derivations': sorted({each.derivation for each in held if each.derivation})})
    with_one = [each for each in events if each['matrices']]
    said = [f'{each["event"]}, {lasting(each["seconds"])}: ' + (
        ', '.join(each['matrices']) if each['matrices'] else 'no current matrix, so not combined')
        for each in events]
    return {'value': '\n'.join(each['event'] for each in with_one),
            'reason': '; '.join(said) + '.', 'events': events}


def _bands(text: str, what: str) -> list[tuple[float, float]]:
    """'20-100, 200-500' as pairs of frequencies."""
    out = []
    for piece in text.replace(';', ',').replace('\n', ',').split(','):
        if not piece.strip():
            continue
        ends = piece.replace(' to ', '-').split('-')
        try:
            low, high = (float(end) for end in ends)
        except ValueError:
            raise bad_request(f'{what} are pairs of frequencies such as "20-100, 200-500", not '
                              f'{piece.strip()!r}') from None
        out.append((low, high))
    return out


def _one_each(text: str, count: int, what: str) -> list[float] | None:
    example = ', '.join(map(str, range(1, min(count, 3) + 1)))
    how = (f'type one number for each of the {count_of(count, "matrix", "matrices")}, in the '
           f'order they are named, such as '
           f'"{example}"' if count > 1 else 'type one number, such as "1"')
    try:
        held = parse_numbers(text, what) if text.strip() else []
    except ProtocolError as error:
        raise bad_request(f'{error.message}: {how}') from None
    if held and len(held) != count:
        raise bad_request(f'{len(held)} {what} for {count_of(count, "matrix", "matrices")}: {how}')
    return held or None


#: the quantity of a source that is a point's own motions, its rotations with them: g, and g/m
MOTIONS_OF_A_POINT = 'interface motions'


def of_motions(data: Any) -> bool:
    """Whether a matrix is of the motions of a point, as a map to a component's interface gives them,
    and not of channels."""
    dofs = {str(each) for each in getattr(data, 'response_dof', ())}
    return bool(dofs) and dofs <= {f'{motion}+' for motion in tc.MOTIONS}


def _square(data: Any, name: str, quantity: str) -> tuple[list[str], np.ndarray, list[str]]:
    """(DOFs, matrix in `UNITS`, notes) of an object's records of one quantity, lines x n x n as
    conj(X_a)·X_b, each pair or its mirror there. `MOTIONS_OF_A_POINT` reads the translations and the
    rotations, these in g/m: what a sensor a meter from the point would read."""
    from hertzforge.core.matrix_checks import _completed, spectral_matrix

    if quantity == MOTIONS_OF_A_POINT:
        channels, matrix, filled = spectral_matrix(data)
        strange = [dof for dof, held in channels if held != (
            'angular_acceleration' if _is_rotation(dof) else 'acceleration')]
        if strange:
            raise ValueError(f'{name} holds {", ".join(strange)} in another quantity than an '
                             'acceleration; declare its units')
        dofs = [dof.removesuffix('+') for dof, _quantity in channels]
        matrix, notes = _completed(matrix, filled, dofs)
        # one meter times rad/s² is m/s², so both are divided alike
        return dofs, matrix / si_factor(UNITS['acceleration']) ** 2, [
            f'{name}: {note}' for note in notes]
    channels, matrix, filled = spectral_matrix(data, quantity=quantity)
    apart = sorted({dof for dof, held in spectral_matrix(data)[0] if held != quantity}
                   if channels else ())
    if not channels:
        raise Needs(f'{name} holds no matrix of {quantity}; declare its units, or choose '
                    'another quantity', 'quantity')
    dofs = [dof for dof, _quantity in channels]
    try:
        matrix, notes = _completed(matrix, filled, dofs)
    except ValueError as error:
        raise ValueError(f'{name}: {error}') from None
    if apart:
        notes = [*notes, (f'only its {quantity} is read, and not what it holds at '
                          f'{", ".join(apart)}' + (
                              '. Reference in Table Coordinates takes a point\'s rotations with '
                              'its translations' if of_motions(data) else ''))]
    return dofs, matrix / si_factor(UNITS[quantity]) ** 2, [f'{name}: {note}' for note in notes]


def _in_region(project: Any, params: Mapping[str, Any], name: str) -> tuple[Any, list[str]]:
    """(a source as an operation reads it, what is said of that): the object itself where no
    region is named, as in every step recorded before there was one, else a copy with the region's
    channels alone (`core.component.Region.narrow`)."""
    region = params.get('region') or ''
    if not region:
        return project[name], []
    with core_refusals():
        data, found = project[region].narrow(project[name], name)
    only = f'{name}: only the channels of the region {region} are read, {first_few(found.kept)}'
    return data, [only, *([f'{found.said} {region}'] if found.said else ())]


def _region_read(params: Mapping[str, Any]) -> dict[str, list[str]]:
    """The region among what a step reads; nothing where none is named."""
    return {'region': [params['region']]} if params.get('region') else {}


def _said_region(params: Resolved) -> Resolved:
    """The params without a blank region: a step that reads every channel is recorded as it was
    before there were regions."""
    if params.get('region'):
        return params
    return Resolved({key: value for key, value in params.items() if key != 'region'},
                    params.given - {'region'})


def _adders(params: Mapping[str, Any], count: int) -> list[float]:
    """The uncertainty of each matrix; none in a step recorded before there was a place for it."""
    held = _one_each(params.get('adders', ''), count, 'adders') or [0.0] * count
    for value in held:
        if not value >= 0.0:
            raise bad_request(f'an uncertainty of {value:g} dB would take level off a matrix: type '
                              'the decibels to add, 0 or more', of_param('adders'))
    return held


def _listed(project: Any, derivation: str) -> dict[str, dict[str, Any]]:
    """What the events of the derivation's environment say of the objects worked on
    (`listed_sources`), whichever derivation of it made them: this derivation's own words first."""
    called, life, _record = _life_of(project, derivation)
    if life is None:
        return listed_sources(project, derivation)
    out: dict[str, dict[str, Any]] = {}
    for name, other in list(project.items()):
        if type(other).__name__ == 'DerivationRecord' and name != derivation and (
                other.aliases.get(other.environment, other.environment) == called):
            out.update(listed_sources(project, name))
    return {**out, **listed_sources(project, derivation)}


def _with_terms(project: Any, params: Resolved, names: Sequence[str], averaged: bool = True
                ) -> tuple[Resolved, list[str], list[SpecifyFinding]]:
    """The params with a blank weight or adder filled in from the derivation's event, so that the
    step says what was applied and a replay applies the same; what is said of it; and the weights
    a person accepted are left out of levels that are no average of the records."""
    listed = _listed(project, params['derivation'])
    filled, notes, found = {}, [], []
    if not str(params.get('weights', '')).strip():
        weights = {name: float(listed[name]['weight']) if name in listed else 1.0
                   for name in names}
        notes += alone(weights)
        if unequal(weights) and averaged:
            filled['weights'] = ', '.join(repr(weights[name]) for name in names)
            notes.append('Weighted as the event states: ' + ', '.join(
                f'{name} {value:g}' for name, value in weights.items()))
        elif unequal(weights):
            found.append(cannot_apply(
                project, params, 'weight', weights, 'level_limit',
                'A limit of the levels', 'it is a statistic of the records alike'))
    if not str(params.get('adders', '')).strip():
        adders = {name: float(listed[name]['uncertainty_db']) if name in listed else 0.0
                  for name in names}
        if any(adders.values()):
            filled['adders'] = ', '.join(repr(adders[name]) for name in names)
            notes += [f'{value:g} dB of uncertainty added to {name}, as the event states'
                      for name, value in adders.items() if value]
    return Resolved({**params, **filled}, params.given - set(filled)), notes, found


def _events_typed(text: str, names: Sequence[str]) -> list[tuple[str, float | None]]:
    """(event, its time in service or None) of each matrix, from "Cruise: 600; Climb: 60"."""
    held = typed_units.event_times(text)
    if len(held) != len(names):
        raise bad_request(f'{count_of(len(held), "event")} for '
                          f'{count_of(len(names), "matrix", "matrices")}')
    return [(event or name, seconds) for (event, seconds), name in zip(held, names, strict=True)]


def _plain(event: str) -> str:
    """An event's name without the signs that part events in the Events field."""
    return ' '.join(event.translate(str.maketrans(';,:', '   ')).split())


def _life_of(project: Any, derivation: str) -> tuple[str, Any, Any]:
    """(the environment's name, the environment, the record) of a derivation; None where there is
    none, as in a preview's copy."""
    record = project[derivation] if derivation else None
    called = '' if record is None else record.aliases.get(record.environment, record.environment)
    return called, project.get(called) if called else None, record


def _events_known(project: Any, derivation: str, names: Sequence[str]
                  ) -> tuple[dict[str, list[str]], dict[str, float]]:
    """(the events each of these objects is of, by what it was made from
    (`core.event_lineage.events_of`); the time in service of each event of the derivation's
    environment)."""
    called, life, record = _life_of(project, derivation)
    if life is None:
        return {name: [] for name in names}, {}
    seconds = {_plain(event['name']): float(event['duration_s'] * event['occurrences'])
               for event in life.events}
    if len(seconds) < len(life.events):                     # two names the field could not part
        return {name: [] for name in names}, {}
    return ({name: sorted(map(_plain, events_of(project, called, name, record.event)))
             for name in names}, seconds)


def _asked_whose(names: Sequence[str], of: Mapping[str, list[str]],
                 in_service: Mapping[str, float]) -> None:
    """Refuse, asking, where which matrix is of which event cannot be told."""
    if len(names) < 2 or len(in_service) < 2:
        return
    said = [f'{name} is of {" and ".join(of[name])}' if of[name] else f'no event lists {name}'
            for name in names if len(of[name]) != 1]
    if said:
        raise refused(f'Which event each matrix is of cannot be told: {"; ".join(said)}. Name the '
                      'event of each matrix in Events, in the order the matrices are named ('
                      + ', '.join(names) + '), such as "'
                      + '; '.join((of[name] or list(in_service))[0] for name in names) + '"',
                      detail=of_param('events'))


def _with_exposures(project: Any, params: Resolved, names: Sequence[str]
                    ) -> tuple[Resolved, list[str]]:
    """The params with every matrix's event written out, its time in service and the weights that
    say the same, and what is said of them. Times typed are used by both ways to combine: the
    annex's average is weighted by time. Weights typed beside them have to give the events the
    same shares, and are refused where they do not. With no time typed, the environment's times are
    taken, by both; weights typed stand in their place, and a note says so where the environment's
    times differ. A sum of damage is refused where an event has no time. Which event a matrix is of
    is told by what it was made from, and asked where that does not say. Several events with no way
    of combining them chosen are refused; the records of one are averaged."""
    summed = _method_of(params) == 'damage_weighted'
    typed = str(params.get('events') or '').strip()
    if params.get('method', 'annex') != 'annex':
        if typed:
            raise refused('Events sets nothing for a limit of the levels, which takes the records '
                          'alike; leave it blank')
        return params, []
    whose, in_service = _events_known(project, params['derivation'], names)
    if not typed:
        _asked_whose(names, whose, in_service)
    listed = {name: held[0] for name, held in whose.items() if len(held) == 1}
    held = (_events_typed(typed, names) if typed
            else [(listed.get(name, name), None) for name in names])
    of = [event for event, _time in held]
    events = list(dict.fromkeys(of))
    if not params.get('combine_by') and being_replayed() is None:
        # a matrix no event is known for goes by its own name, which is no event
        several = events if typed else list(dict.fromkeys(filter(None, map(listed.get, names))))
        if len(several) > 1:
            named = ', '.join(several[:-1]) + f' and {several[-1]}'
            raise refused(f'The matrices are of more than one event, {named}, and no way of '
                          f'combining them is chosen for you: choose one in {COMBINE_BY.label}. '
                          + rm.COMBINE_READING,
                          detail=of_param('combine_by'))
        params = Resolved({**params, 'combine_by': 'annex'}, params.given - {'combine_by'})
    given = _one_each(str(params.get('weights', '')).strip(), len(names), 'weights')
    own = _listed(project, params['derivation'])
    weights = given or [float(own[name]['weight']) if name in own else 1.0 for name in names]
    totals = [sum(weight for weight, its in zip(weights, of, strict=True) if its == event)
              for event in events]
    timed = any(time is not None for _event, time in held)
    known = {event: in_service.get(event) for event in events}
    times: dict[str, float | None] = dict.fromkeys(events)
    # a step recorded before the environment's times weighed the average holds none, and is
    # replayed as it was
    stated = (not summed and not timed and not given and len(events) > 1
              and all(known.values()) and being_replayed() is None)
    if timed or stated or (summed and not (given and len(events) == len(names))):
        for event, time in held:
            if time is not None and not (np.isfinite(time) and time > 0):
                raise refused(f'the time in service of {event} is a number of seconds above zero')
            time = known[event] if time is None else time
            if times[event] not in (None, time):
                raise refused(f'{event} is given two times in service')
            times[event] = time
        without = [event for event in events if times[event] is None]
        if without and len(events) > 1:
            raise refused(f'{", ".join(without)} has no time in service, and others do; give each '
                          'event its time in Events' if timed else
                          f'{", ".join(without)}: no exposure is known, since no event of this '
                          'environment lists it and none is typed. The damage-weighted sum needs '
                          'the time each event stands for: name the event of each matrix and its '
                          'time in Events, or list it as a source of its event',
                          detail=of_param('events'))
        if without:
            times = dict.fromkeys(events)
    shares = [float(time) for time in times.values() if time is not None]
    said = []
    if shares:
        parts = [share / sum(shares) for share in shares]
        if given and not np.allclose([total / sum(totals) for total in totals], parts,
                                     rtol=0.01, atol=0):
            raise refused('the weights typed contradict the times in service of the events: they '
                          'give ' + ', '.join(
                              f'{event} {total / sum(totals):.3g} of the time where its time gives '
                              f'{part:.3g}' for event, total, part in zip(events, totals, parts,
                                                                          strict=True))
                          + '. Leave Weights blank to weigh by the times, or make them agree')
        weights = [weight * shares[events.index(its)] / totals[events.index(its)]
                   for weight, its in zip(weights, of, strict=True)]
        if (timed or stated) and len(names) > 1:
            said.append('The average is weighted by the event times '
                        + ('typed: ' if timed else 'the environment states: ') + ', '.join(
                f'{name} {lasting(weight)}' for name, weight in zip(names, weights, strict=True))
                + ('. The weights typed agree with them' if given else ''))
    elif not summed and len(events) > 1 and all(known.values()):
        parts = [known[event] / sum(known.values()) for event in events]
        if not np.allclose([total / sum(totals) for total in totals], parts, rtol=0.01, atol=0):
            said.append(f'{events[0]} lasts {lasting(known[events[0]])}, ' + ', '.join(
                f'{event} {lasting(known[event])}' for event in events[1:])
                + ' in the environment, and the average is not weighted by these times but by the '
                  'weights typed; leave Weights blank to weigh by them')
    filled: dict[str, Any] = {}
    lasts = {event: known[event] if times[event] is None else times[event] for event in events}
    if not params['service_seconds'] and all(lasts.values()):
        filled['service_seconds'] = float(sum(filter(None, lasts.values())))
        said.append(f'Time in service: {lasting(filled["service_seconds"])}, that of '
                    + ', '.join(events) + (' as typed in Events' if timed else
                                           ' in the environment'))
    if typed or (len(names) > 1 and any(name in listed for name in names)):
        filled['events'] = '; '.join(
            event if times[event] is None else f'{event}: {times[event]!r}' for event in of)
    if shares or (summed and not given):
        filled['weights'] = ', '.join(map(repr, weights))
    params = Resolved({**params, **filled}, params.given - {
        key for key in filled if key == 'service_seconds'
        or not (typed if key == 'events' else given)})
    if not summed:
        return params, said
    service = params['service_seconds']
    exposures = shares or ([1.0] if len(events) == 1 else weights)
    said.append('Exposures, the time in service shared by event: ' + ', '.join(
        f'{event} {lasting(service * share / sum(exposures))}' + (
            '' if of.count(event) == 1 else ' (the average of ' + ', '.join(
                name for name, its in zip(names, of, strict=True) if its == event) + ')')
        for event, share in zip(events, exposures, strict=True)))
    recorded = [event for event in events if known[event] is not None]
    total = sum(known[event] for event in recorded)
    if recorded and not np.isclose(total, service, rtol=1e-6):
        said.append(f'The time in service given is {lasting(service)}, and {", ".join(recorded)} '
                    f'{"lasts" if len(recorded) == 1 else "last"} {lasting(total)} in all')
    return params, said


def _method_of(params: Mapping[str, Any]) -> str:
    """The method of `core.reference_matrix` the params ask for. A step recorded before there was
    a choice of how records are combined holds none, and was the annex's."""
    by, method = params.get('combine_by') or 'annex', params.get('method', 'annex')
    if method != 'annex' and by != 'annex':
        raise refused('a limit of the levels is not made of a damage-weighted sum; choose one',
                      detail=of_param('combine_by', 'method'))
    return by if method == 'annex' else method


def _room(project: Any, names: Sequence[str], doing: str, copies: tuple[float, float],
          channels: int = 0, region: str = '') -> None:
    """Refuse, before anything is allocated, what would take more memory than one step may.
    `copies` is how many matrices of the largest source's size are held at the peak: so many
    whatever is read, and so many for each source (measured at 32 channels by 3,200 lines, with 2
    to 8 sources), to which the 2.5 the project itself holds of each are added. `channels` is the size of what is made, where that may be the larger, and `region` the
    one whose channels alone are read."""
    from hertzforge.core.data import DataArray
    from hertzforge.core.memory import refuse_over

    sizes = [(len(project[region].select(data).kept if region else set(data.response_dof)),
              len(data.abscissa)) for data in
             (project[name] for name in names) if isinstance(data, DataArray)]
    if not sizes:
        return
    most, lines = max(max(count for count, _lines in sizes), channels), max(
        lines for _count, lines in sizes)
    refuse_over((copies[0] + (copies[1] + 2.5) * len(names)) * 16.0 * lines * most ** 2,
                f'{doing} {count_of(len(names), "matrix", "matrices")} of '
                f'{count_of(most, "channel")} by {count_of(lines, "line")}',
                'Take fewer channels, fewer lines (a narrower band or a coarser line spacing) or '
                'fewer matrices at a time')


def _records(project: Any, params: Mapping[str, Any]
             ) -> tuple[list[rm.RecordMatrix], list[str]]:
    """Each matrix named as a `RecordMatrix`, and what was done to read them."""
    names = _sources(project, params)
    _room(project, names, 'Deriving from', (6.0, 6.7), region=params.get('region') or '')
    weights = _one_each(params['weights'], len(names), 'weights') or [1.0] * len(names)
    given = _one_each(params['averages'], len(names), 'averages')
    adders = _adders(params, len(names))
    text = str(params.get('events') or '').strip()
    events = _events_typed(text, names) if text else [('', None)] * len(names)
    out, notes = [], []
    full, _found = band_ends.shared(project, names)
    known = _events_known(project, params.get('derivation') or '', names)[0]
    for k, name in enumerate(names):
        data, narrowed = _in_region(project, params, name)
        dofs, matrix, said = _square(data, name, params['quantity'])
        lines, matrix = _filled(np.asarray(data.abscissa, dtype=float), matrix, full)
        if len(dofs) < 2 and params['quantity'] != MOTIONS_OF_A_POINT:
            raise ValueError(f'{name} holds one channel, and a reference matrix is of several; '
                             'Derive Specification takes one')
        notes += [*narrowed, *said]
        if given is not None:
            averages = given[k]
        else:
            worth = getattr(data, 'statistical_dof', None)
            if worth is None or not np.isfinite(worth).all():
                raise Needs(f'{name} does not say how many averages it is worth; give them',
                            'averages')
            averages = float(np.min(worth)) / 2.0
        # every term alike, so the coherence and the phase are as measured
        matrix = matrix * db_ratio(adders[k], what='an uncertainty')
        out.append(rm.RecordMatrix(lines, matrix, tuple(dofs), averages, weights[k],
                                   UNITS.get(params['quantity'], UNITS['acceleration']), name,
                                   data.source, *events[k], known_event=' and '.join(known[name])))
    return out, notes


def _filled(lines: np.ndarray, matrix: np.ndarray, full: tuple[float, float] | None
            ) -> tuple[np.ndarray, np.ndarray]:
    """The lines and the matrix inside the band the data fills (`band_ends`)."""
    if full is None:
        return lines, matrix
    keep = (lines >= full[0]) & (lines <= full[1])
    return lines[keep], matrix[keep]


def _band(params: Mapping[str, Any], records: Sequence[rm.RecordMatrix]
          ) -> tuple[float, float] | None:
    """The band asked for, an end not given the records' own; None for every line."""
    if not params['low'] and not params['high']:
        return None
    f = records[0].frequencies
    return params['low'] or float(f[f > 0][0]), params['high'] or float(f[-1])


def _weighing(project: Any, params: Mapping[str, Any], names: Sequence[str],
              records: Sequence[rm.RecordMatrix]) -> list[str]:
    """Where a weight or an adder typed is not what the derivation's event says."""
    if not params['derivation']:
        return []
    record = project[params['derivation']]
    life = project.get(record.aliases.get(record.environment, record.environment))
    if life is None:                                # a preview's copy, which has no environment
        return []
    listed, out = _listed(project, params['derivation']), []
    # weights that are the times of the events are no departure from the sources' own
    typed = str(params['weights']).strip() and all(r.event_weight is None for r in records)
    adders = _adders(params, len(names))
    for name, held, adder in zip(names, records, adders, strict=True):
        if name not in listed:
            if apart := unlisted(project, params['derivation'], [name]):
                out.append(apart.rstrip('.'))
            continue
        if typed and listed[name]['weight'] != held.weight:
            out.append(f'{name} was given the weight {held.weight:g}, and the event says '
                       f'{listed[name]["weight"]:g}')
        if listed[name]['uncertainty_db'] != adder:
            out.append(f'{name} was given {adder:g} dB of uncertainty, and the event says '
                       f'{listed[name]["uncertainty_db"]:g}')
    return out


def _counted(project: Any, params: Mapping[str, Any], records: Sequence[rm.RecordMatrix]
             ) -> tuple[list[str], list[SpecifyFinding]]:
    """(what the count of records is of, a finding where fewer units, articles or vehicles, than
    records are behind it). Units are counted only where the event states one for every record;
    nothing is found from one that states none."""
    if len(records) < 2:
        return [], []
    count, alike = f'The count is of records ({len(records)})', (
        'Records of one unit are not independent of one another, so they can count for less')
    listed = _listed(project, params['derivation'])
    units = [units_of(listed.get(r.label, {})) for r in records]
    if not all(units):
        return [f'{count}, and which unit each came from is not known. {alike}'], []
    held = sorted(set().union(*units))
    if len(held) >= len(records):
        return [f'{count}, and they came from {count_of(len(held), "unit")}: {", ".join(held)}'], []
    many = f'{count_of(len(held), "unit")}'
    return [f'{count}, and they came from {many}: {", ".join(held)}. {alike}'], [_finding(
        'fewer_units', ', '.join(r.label for r in records), measured=float(len(held)), limit=float(len(records)),
        unit='units', measure='behind the records',
        effect=f'{count_of(len(records), "record")} came from {many}. {alike}, and the matrix says less of '
               'how one unit differs from the next.',
        facts={'units': held},
        details={'units': {r.label: sorted(each)
                           for r, each in zip(records, units, strict=True)}})]


def _accepted(project: Any, params: Mapping[str, Any], finding: str, reason: bool = False
              ) -> dict[str, Any]:
    """The acceptance of `finding` a person recorded in the derivation (or, in a replay, in the
    record replayed); refused, with what to do, when there is none, or none with the reason a
    rule asks for."""
    name = params['derivation']
    found = acceptance_of(project[name] if name else None, finding, project)
    if found is None:
        raise refused(f'this needs a person\'s acceptance: in the derivation, accept the finding '
                      f'"{finding}" by that name'
                      + (', with the reason in your words' if reason else '')
                      + (', and run this again' if name else ', and run this as a step of it'),
                      detail=of_param('derivation'))
    if reason and not found['text'].strip():
        raise refused(f'"{finding}" was accepted by {found["by"]} with no reason; this one needs '
                      'a stated reason')
    return found


def _is_accepted(project: Any, params: Mapping[str, Any], finding: str) -> bool:
    """Whether a person accepted `finding` there."""
    name = params['derivation']
    return acceptance_of(project[name] if name else None, finding, project) is not None


def cap_acceptance(names: Sequence[str]) -> str:
    """What a person accepts, by this name, before a level goes past the cap: the finding that
    the cap holds it, as the findings call it."""
    return FindingName(f'{KINDS["cap_held"][0]} ({", ".join(names)})',
                       key_of('past_the_cap', names))


def motion_acceptance(motion: str, names: Sequence[str]) -> str:
    """The same, for a motion the sensors resolve poorly."""
    return FindingName(f'{motion} of {", ".join(names)} specified though poorly resolved',
                       key_of('poor_motion', motion, names))


def band_acceptance(low: float, high: float, name: str) -> str:
    """The same, for a band some gauges could not be checked in."""
    return FindingName(f'{hertz(low, high)} of {name} used though checked in part',
                       key_of('band_in_part', low, high, name),
                       f'{low_to_high(low, high):g} Hz of {name} used though checked in part')


def approximate_acceptance(name: str, cross: str = 'independent_drives') -> str:
    """The same, for cross terms from drives that do not give the levels: independent ones, or
    any at all."""
    drives = 'independent drives cannot' if cross == 'independent_drives' else 'no drives can'
    return FindingName(f'Approximate cross terms of {name} where {drives} give the levels',
                       key_of('approximate_cross', cross, name))


# ---- findings ------------------------------------------------------------------------------


def _finding(kind: str, record: str, **given: Any) -> SpecifyFinding:
    return SpecifyFinding.of(kind, record_name=record, **given)


def _of_core(found: Mapping[str, Any], record: str, details: Mapping[str, Any] | None = None,
             **more: Any) -> SpecifyFinding:
    """A finding of the core's, a plain mapping, as a `SpecifyFinding`."""
    where, size = found['where'], found['size']
    measured, limit, measure, unit = {
        'low_level_unusable': (size.get('share'), size.get('allowed'), 'of the lines', ''),
        'levels_out_of_reach': (size.get('worst_db'), size.get('allowed_db'), 'at worst', 'dB'),
        'rigid_fit': (size.get('relative_residual'), size.get('allowed'),
                      'of the gauges\' mean autospectrum', ''),
        'gauge_unchecked': (size.get('redundancy'), size.get('needed'),
                            'of a departure shown', ''),
        'sum_high_in_damage': (size.get('excess_db'), size.get('look_db'),
                               'over the damage-equivalent level, over the band', 'dB'),
        'coherence_disagrees': (size.get('spread'), size.get('limit'),
                                f'apart at worst, over {size.get("records")} records', ''),
        'average_low_in_damage': (size.get('shortfall_db'), size.get('look_db'),
                                  f'under a Miner sum, over {size.get("over")}', 'dB'),
        'motions_poorly_resolved': (size.get('condition'), size.get('limit'),
                                    'as the condition number', '') if 'condition' in size else (
            max(size.get('noise_raised', {}).values(), default=None), size.get('limit'),
            'times the gauges\' noise is raised', ''),
        'limits_refused_by_controller': (size.get('rank'), size.get('of'),
                                         'motions resolved', ''),
    }.get(found['kind'], (None, None, '', ''))
    said = {'default_action': found['default_action'],
            'actions': tuple(a for a in found['actions'] if a != found['default_action']),
            'person_only': found['person_only'], **more}
    if found['kind'] == 'levels_out_of_reach' and not found['person_only']:
        # the levels stand as given and the drives come near: said, and not asked
        said['severity'] = 'note'
    # the event is in the words of the channel, and a size the core gives is all the words say
    pairs = [' and '.join(pair) for pair in where.get('pairs') or ()]
    facts = {**({'channels': pairs, 'event': where['event'] or None} if pairs else
                {'channels': [where.get('channel') or where.get('gauge') or where.get('motions')],
                 'event': where['event']} if where.get('event') else {}),
             'size': size}
    return _finding(
        found['kind'], where.get('record') or record,
        channel_name=str(first_few(pairs, 'pairs') or where.get('channel') or where.get('gauge')
                         or ', '.join(where.get('motions') or ()))
        + (f' in {where["event"]}' if where.get('event') else ''),
        bands=tuple((float(a), float(b)) for a, b in where.get('bands') or ()),
        measured=measured, limit=None if measured is None else limit, measure=measure, unit=unit,
        effect=found['effect'][0].upper() + found['effect'][1:] + '.',
        details={'where': where, 'size': size,
                 **({'sheet': found['sheet']} if 'sheet' in found else {}),
                 **({'pairs': size['pairs']} if pairs else {}), **(details or {})}, facts=facts, **said)


def _entered_by(params: Resolved) -> str:
    """Who entered the hold of a damage-weighted sum, as its sentence has it."""
    chosen = choice_of(params, 'hold_db')
    if chosen['by'] == 'default':
        return 'as every such sum was when the step was first made, and entered by nobody'
    name = str(chosen.get('name') or '').strip()
    if chosen['by'] == 'agent':
        return f'entered by the agent {name}'.rstrip()
    return f'entered by {name or PERSON}'


def _sum_against_highest(ref: rm.ReferenceMatrix, record: str, entered: str) -> list[SpecifyFinding]:
    """How a damage-weighted sum stands against the highest measured level, for the specification's
    sheet: not held, with how far each channel is over it and what the sum over-tests by; or held at
    a figure, with who entered that, what it took and what it can cost. A caution, which stops
    nothing. None for a sum a person let past the cap when every one was held at it, which
    `cap_lifted` says."""
    if ref.method != 'damage_weighted' or not ref.levels or ref.settings.get('accept_above_cap'):
        return []
    hold, rows = rm.hold_of(ref.settings), ref.levels
    stands = few_said([f'{row["channel"]} stands {rm.above_highest(row)}' for row in rows], NAMED, '; ')
    channels = [{'channel': row['channel'], 'over_db': row['over_highest_db'],
                 'worst_line_db': row['worst_line_over_highest_db'],
                 'worst_line_hz': row['worst_line_over_highest_hz'],
                 'asked_db': row['compression_db'] + row['margin_db'],
                 'delivered_db': row['overall_change_db'], 'lines': row['lines_held_by_cap'],
                 'overall': row['held_by_overall_cap']} for row in rows]
    facts = {'channels': [row['channel'] for row in rows], 'hold_db': hold,
             'over_db': [row['over_highest_db'] for row in rows],
             'lines_db': [row['worst_line_over_highest_db'] for row in rows]}
    if hold is None:
        events = rm.events_of(ref.records)
        said = f'The damage-weighted sum is not held above the highest measured level: {stands}. ' + (
            f'It is a sum of {events} events, and is expected to over-test. Its excess '
            f'{rm.OVER_TEST}.' if events > 1 else
            'It is of one event, so nothing is added to it by summing.')
        return [_finding(
            'sum_not_held', record, channel_name=first_few(facts['channels']), facts=facts,
            measured=max(facts['over_db']), unit='dB',
            measure='above the highest measured, over the band', effect=said,
            details={'channels': channels, 'events': events, 'sheet': said})]
    held = [row for row in rows if row['held_by_overall_cap'] or row['lines_held_by_cap']]
    at = f'at {hold:g} dB above the highest measured level, {entered}'
    if not held:
        said = f'The damage-weighted sum was to be held {at}. No channel reached that, so nothing was taken off.'
        return [_finding('sum_held', record, channel_name='', severity='note', facts=facts,
                         effect=said, details={'channels': channels, 'sheet': said})]
    short = []
    for row in held:
        over = row['damage_weighted_over_equivalent_db']
        short.append(f'{row["channel"]}: {row["compression_db"] + row["margin_db"]:.2f} dB over the '
                     f'average is asked for over the band, and {row["overall_change_db"]:.2f} dB is '
                     f'delivered, {abs(over):.2f} dB {"under" if over < 0 else "over"} the '
                     'damage-equivalent level')
    said = (f'The damage-weighted sum is held {at}, over the band and at each line. '
            f'{few_said(short, NAMED, "; ")}. {rm.hold_takes(hold).strip()}')
    return [_finding(
        'sum_held', record, channel_name=first_few([row['channel'] for row in held]), facts=facts,
        measured=max(row['compression_db'] + row['margin_db'] for row in held), unit='dB',
        measure='asked for over the average', effect=said, details={'channels': channels, 'sheet': said})]


def _of_reference(ref: rm.ReferenceMatrix, record: str, fill: str = '', entered: str = ''
                  ) -> list[SpecifyFinding]:
    """Every repair, the pairs set to zero, the caps and the core's findings of a reference, `fill`
    the way its cross terms were filled when only its levels were known, `entered` who entered the
    hold of a damage-weighted sum (`_entered_by`). `record` names every
    record it was made of, so that a finding of the whole is not read as one of its first. What
    one rule did to many channels or pairs is one finding that names them, with each in its
    details."""
    out = []
    for each in ref.repairs:
        said = each.describe()
        out.append(_finding(
            'cross_terms_repaired', record, channel_name=f'after the {each.stage} step',
            facts={'channels': [], 'after': each.stage, 'how': each.how,
                   'lines': int(each.frequencies.size), 'worst_eigenvalue': each.worst_eigenvalue},
            bands=((float(each.frequencies[0]), float(each.frequencies[-1])),),
            measured=each.coherence_change, measure='largest change in a coherence',
            effect=said[0].upper() + said[1:] + '.',
            details={'lines': each.frequencies.size, 'how': each.how,
                     'worst_eigenvalue': each.worst_eigenvalue}))
    if ref.zeroed:
        # one fact however many pairs it holds for: the coherence rule and the bands act on them all
        pairs = [' and '.join(each.pair) for each in ref.zeroed]
        lines = [each.low_coherence + each.outside_bands for each in ref.zeroed]
        why = [f'{count_of(most, "line")}{" at most" * (len(pairs) > 1)} '
               f'{words}' for most, words in (
            (max(each.low_coherence for each in ref.zeroed),
             'where its coherence is too low to tell from noise or under the floor'),
            (max(each.outside_bands for each in ref.zeroed),
             'outside the bands the cross terms are kept in')) if most]
        out.append(_finding(
            'pair_zeroed', record, channel_name=first_few(pairs, 'pairs'),
            facts={'channels': pairs, 'lines': [[each.low_coherence, each.outside_bands]
                                                for each in ref.zeroed]},
            measured=float(max(lines)), unit='lines',
            measure=f'of {ref.frequencies.size}'
                    + (f', the most of any pair, at {pairs[int(np.argmax(lines))]}'
                       if len(pairs) > 1 else ''),
            effect=f'{"Its" if len(pairs) == 1 else "Each pair\'s"} cross term is zero at '
                   f'{" and ".join(why)}.',
            details={'pairs': [{'pair': pair, 'low_coherence': each.low_coherence,
                                'outside_bands': each.outside_bands}
                               for pair, each in zip(pairs, ref.zeroed, strict=True)]}))
    reason = ref.settings.get('accept_above_cap')
    out += _sum_against_highest(ref, record, entered)
    held = [row for row in ref.levels if ref.method == 'annex'
            and (row['held_by_overall_cap'] or row['lines_held_by_cap'])]
    if held:
        asked = [row['compression_db'] + row['margin_db'] for row in held]
        said = []
        for row, by in zip(held, asked, strict=True):
            over = row['annex_over_equivalent_db']
            said.append(f'{row["channel"]}: {by:.2f} dB over the average is asked for over the '
                        f'band, and {row["overall_change_db"]:.2f} dB is delivered, '
                        f'{abs(over):.2f} dB {"under" if over < 0 else "over"} the '
                        'damage-equivalent level')
        out.append(_finding(
            'cap_held', record, channel_name=first_few([row['channel'] for row in held]),
            facts={'channels': [row['channel'] for row in held], 'rule': 'compression', 'levels': [
                [by, row['overall_change_db'], row['annex_over_equivalent_db']]
                for row, by in zip(held, asked, strict=True)]},
            measured=max(asked), unit='dB', measure='asked for over the average',
            effect=f'{"Its level is" if len(held) == 1 else "Their levels are"} held to '
                   f'{rm.CAP_DB:g} dB above the highest measured, over the band or at some of its '
                   'lines, and so carry less than the compression and margin asked for. '
                   f'{few_said(said, NAMED, "; ")}.',
            details={'channels': [{'channel': row['channel'], 'asked_db': by,
                                   'delivered_db': row['overall_change_db'],
                                   'lines': row['lines_held_by_cap'],
                                   'overall': row['held_by_overall_cap']}
                                  for row, by in zip(held, asked, strict=True)]}))
    if reason and ref.highest is not None:
        over = 10.0 * np.log10(ref.autospectra / ref.highest).max(axis=0)
        past = {channel: float(by) for channel, by in zip(ref.channels, over, strict=True)
                if by > rm.CAP_DB * (1 + 1e-9)}
        if past:
            out.append(_finding(
                'cap_lifted', record, channel_name=first_few(list(past)),
                facts={'channels': list(past), 'why': reason, 'over_db': list(past.values())},
                measured=max(past.values()), unit='dB', limit=rm.CAP_DB,
                measure='above the highest measured',
                effect=f'{"It was" if len(past) == 1 else "They were"} let past the cap, '
                       f'accepted: {reason}',
                details={'channels': [{'channel': channel, 'over_db': by}
                                      for channel, by in past.items()]}))
    return out + [_of_core(each, record, {'fill': fill} if fill else None) for each in ref.findings]


def _not_said(notes: Sequence[str], findings: Sequence[SpecifyFinding]) -> list[str]:
    """The notes but for those a finding says already: how each channel stands against its highest
    measured level is one finding that lists them, and the core notes it a channel at a time."""
    if not any(each.kind in ('cap_held', 'cap_lifted', 'sum_held', 'sum_not_held') for each in findings):
        return list(notes)
    return [note for note in notes if not _BY_CHANNEL.search(note)]


#: a note of one channel against its highest measured level; that a limited motion's ceiling is not
#: held no finding says
_BY_CHANNEL = re.compile(r'was held to [\d.e+-]+ dB above its highest measured level'
                         r'|^(?!ceiling: ).*stands .* its highest measured level')


def _before_mapping(project: Any, name: str, effect: str) -> SpecifyFinding:
    """That a reference was derived before its mapping, with Map to Component on offer where the
    project has a map to use it with."""
    has = any(isinstance(each, ComponentMap) for each in project.values())
    actions = tuple(each for each in KINDS['derived_before_mapping'][2]
                    if has or each != 'map_to_component_first')
    return _finding('derived_before_mapping', name, actions=actions, effect=effect)


def _quality(step: Any, findings: Sequence[SpecifyFinding], notes: Sequence[str], first: str,
             records: Sequence[rm.RecordMatrix] = (), adders: Sequence[float] = (),
             **results: Any) -> None:
    """Put what was found, what was noted and what each record is worth in the step, with
    `results` under the names the report has words for. A finding holds an issue only from here."""
    entries = {r.label: {'record': r.label, 'channels': list(r.channels),
                         'equivalent_averages': r.averages, 'weight': r.weight,
                         'applied': applied(r.weight, adder)}
               for r, adder in zip(records, adders, strict=True)}
    entries.setdefault(first, {'record': first})
    entries[first].update(results)
    for each in findings:
        at = each.record_name if each.record_name in entries else first
        entries[at].setdefault('findings', []).append(each.as_dict())
    notes = _not_said(notes, findings)
    if notes:
        entries[first]['notes'] = notes
    step.quality.extend(entries.values())


def _presets(step: Any, *presets: tuple[str, str, Mapping[str, Any]]) -> None:
    for name, reference, sets in presets:
        step.presets.append({'name': name, 'reference': reference, 'sets': dict(sets)})
        if reference and reference not in step.references:
            step.references.append(reference)


def _own(params: Mapping[str, Any], *names: str) -> tuple[str, str, dict[str, Any]]:
    """The preset of values with no published source."""
    return 'This project\'s own', '', {name: params[name] for name in names}


# ---- what is made, and how it is shown -------------------------------------------------------


def _source_of(project: Any, name: str) -> str | None:
    """Where an object says its values came from; None for one that cannot say, a shape set."""
    return getattr(project[name], 'source', None)


def _label(project: Any, names: Sequence[str]) -> str | None:
    """The label of what is made from `names`: simulated when any is, else theirs where all
    agree. One that says nothing leaves the result without one."""
    return rm.combined_source([_source_of(project, name) for name in names])


def _check_of(data: Any) -> str:
    """How the leave-one-out check of the mapping an object rests on came out, as its comment
    says it; '' for one that rests on none."""
    for each in getattr(data, 'comment', None) or ():
        if str(each).startswith(PREDICTED) and CHECKED in str(each):
            return str(each).partition(CHECKED)[2]
    return ''


def _checks_of(project: Any, names: Sequence[str]) -> dict[str, str]:
    """The check of each of `names` that rests on a mapping."""
    return {name: said for name in names if (said := _check_of(project[name]))}


def _of_mapped(project: Any, names: Sequence[str], records: Sequence[rm.RecordMatrix] = (),
               averages: str = '') -> list[SpecifyFinding]:
    """What the mapped ones of `names` leave to know of a reference made from them: their check,
    and a count of averages that is the field's, unless `averages`, as typed, gave others."""
    counted = [] if averages.strip() else [
        _finding('averages_inherited', r.label, measured=r.averages, unit='averages',
                 effect='It takes its count of averages from the field matrix it was predicted '
                        'from, through a mapping. A pair is held to the noise of that many '
                        'averages, which is the field\'s scatter and not the mapping\'s error.')
        for r in records if marks_of(project[r.label])['predicted']]
    return counted + [_finding('rests_on_mapping', name,
                     effect=f'It was {(how := _mapping_said(project[name]))}, so the reference, like it, is '
                            f'{mapped_is(how)}, and no better than that mapping\'s check: '
                            f'{said}.')
            for name, said in _checks_of(project, names).items()]


def _ends(ref: rm.ReferenceMatrix) -> tuple[float, float]:
    return float(ref.frequencies[0]), float(ref.frequencies[-1])


def _mapping_said(obj: Any) -> str:
    """How an object was mapped: through mode shapes, or by the routes of a map to a component."""
    how = how_mapped(obj)
    return how if how.startswith(ROUTE_MARKS) else 'mapped through mode shapes'


def _rests_on(project: Any, names: Sequence[str]) -> list[dict]:
    """The row that says a result is a model's prediction, or of mapped records, for one that is."""
    held = [project[name] for name in names if marks_of(project[name])['predicted']]
    if not held:
        return []
    said = list(dict.fromkeys(mapped_is(how_mapped(each)) for each in held))
    return [v.row('Rests on', 'a model\'s prediction, not a measurement'
                  if 'a model\'s prediction' in said else
                  f'{count_of(len(held), "record")} mapped to the component, not measured there',
                  None, 'warn')]


def _marked(project: Any, obj: Any, names: Sequence[str], predicted: bool = False,
            check: str = '', reached: str = '') -> Any:
    """`obj` with the marks its sources' comments give, said on a record each: an inherited
    table's values, or a model's prediction (`core.environment.marks_of`). With the prediction
    goes how its mapping's check came out: `check`, or what its sources say of theirs. `reached` is
    the words of a map to a component (`core.component_map.ComponentMap.reached`)."""
    check = check or '; '.join(f'{name}: {said}' for name, said
                               in _checks_of(project, names).items())
    marks = marks_of(*(project[name] for name in names))
    # by the routes of a map to a component where `reached` or a source says so
    how = ', '.join(dict.fromkeys(filter(None, (
        reached or (f'{EXPANDED}mode shapes' if predicted else ''),
        how_mapped(*(project[name] for name in names))))))
    said = [mark for mark, on in ((f'{PREDICTED}: {how}' if how else PREDICTED,
                                   bool(how) or marks['predicted']),
                                  (INHERITED, marks['inherited'])) if on]
    comment = [str(each) for each in obj.comment]
    for k, mark in enumerate(said):
        comment[k % len(comment)] = f'{mark}: {comment[k % len(comment)]}'
    if check:
        comment[0] += f'; {CHECKED}{check}'
    obj.comment = comment
    return obj


def _added(project: Any, name: str, obj: Any, beside: str) -> str:
    """Add what was made, linked with what it was made from."""
    added = project.add(name, obj)
    try:
        project.link(beside, added)
    except ValueError:
        # one that does not share its source's geometry is a result all the same
        pass
    return added


def _pairs(n: int) -> list[tuple[int, int]]:
    return [(i, j) for i in range(n) for j in range(i + 1, n)]


#: the coherence at or under which a cross term is zero but for rounding: its phase says nothing
LEAST_COHERENCE = 1e-9


def matrix_views(title: str, ref: rm.ReferenceMatrix) -> list[dict]:
    """A matrix as its levels, and the coherence and phase of every pair as curves, with
    the coherence of more than `MANY_PAIRS` as rows of a map too."""
    f, names = ref.frequencies, ref.channels
    levels = ref.autospectra
    out = []
    for unit in dict.fromkeys(ref.units):
        out.append(v.spectrum(
            f'{title}: levels', FREQUENCY, v.axis('Level', density_label(pretty_unit(unit)), 'log'),
            [v.drawable(name, 'reference', f, levels[:, k], positive=True, x_above_zero=True)
             for k, name in enumerate(names) if ref.units[k] == unit], link='frequency'))
    pairs = _pairs(len(names))
    if not pairs or ref.cross_terms == rm.CROSS_NONE:
        return out
    coherence = np.array([ref.coherence(i, j) for i, j in pairs])
    out.append(v.spectrum(
        f'{title}: coherence', FREQUENCY, v.axis('Coherence', None, 'linear'),
        [v.drawable(f'{names[i]} and {names[j]}', 'reference', f, each, x_above_zero=True)
         for (i, j), each in zip(pairs, coherence, strict=True)], link='frequency'))
    out.append(v.spectrum(
        f'{title}: phase', FREQUENCY, v.axis('Phase', '°', 'linear'),
        # a term that is zero but for rounding has no phase to draw
        [v.drawable(f'{names[i]} and {names[j]}', 'reference', f,
                    np.where(each > LEAST_COHERENCE, ref.phase(i, j), np.nan), x_above_zero=True)
         for (i, j), each in zip(pairs, coherence, strict=True)], link='frequency'))
    if len(pairs) > MANY_PAIRS:
        out.append(v.heatmap(
            f'{title}: coherence of every pair', 'Pair',
            [f'{names[i]} and {names[j]}' for i, j in pairs], FREQUENCY, f,
            coherence, 'Coherence', None,
            edges=v.drawn_edges(ref, f)))
    return out


def _said(findings: Sequence[SpecifyFinding], notes: Sequence[str]) -> list[dict]:
    """The findings as a table, with what each does by default, and the notes."""
    out, notes = [], _not_said(notes, findings)
    if findings:
        from hertzforge.core.specify_findings import ACTIONS
        out.append(v.table('Findings', ('Finding', 'On', 'What It Does', 'By Default',
                                        'Needs a Person'), [
            [each.title, ', '.join(x for x in (each.record_name, each.channel_name) if x),
             each.effect, ACTIONS[each.default_action],
             # one that only a person may act on, and that holds nothing up, needs none
             'Yes' if each.person_only and each.severity == 'blocks' else 'No']
            for each in findings]))
    if notes:
        out.append(v.reading('Notes', v.notes(dict.fromkeys(notes), 'info')))
    return out


def _rounded(decibels: float) -> float:
    """Decibels to a thousandth, with no sign on a zero."""
    return round(decibels, 3) + 0.0


def _shortfalls(ref: rm.ReferenceMatrix) -> dict[str, Any]:
    """How far each channel's average is under the exponent-power mean of the records' levels,
    as a step's quality holds it; empty for one record and for a method with no exponent."""
    held = {row['channel']: {'over_the_band_db': _rounded(row['damage_shortfall_db']),
                             'at_the_worst_line_db': _rounded(row['worst_line_shortfall_db']),
                             'worst_line_hz': row['worst_line_hz']}
            for row in ref.levels if 'damage_shortfall_db' in row}
    return {'average_under_miner_sum': held} if held else {}


def _shortfall_view(ref: rm.ReferenceMatrix) -> list[dict]:
    return [v.table('Average Against a Miner Sum',
                    ('Channel', 'Low Over the Band [dB]', 'Low at the Worst Line [dB]',
                     'Worst Line [Hz]'),
                    [[channel, *(f'{value:g}' for value in each.values())]
                     for channel, each in held.items()])
            for held in _shortfalls(ref).values()]


def _apart(ref: rm.ReferenceMatrix) -> dict[str, Any]:
    """How far each channel of the damage-weighted sum is over the annex method's, as a step's
    quality holds it, and how far each of the two is as delivered over the damage-equivalent
    level, with the margin asked for beside it, whichever made the reference; empty for any other method."""
    held = {row['channel']: {
        'over_the_band_db': _rounded(row['damage_weighted_over_annex_db']),
        'at_the_worst_line_db': _rounded(row['worst_line_over_annex_db']),
        'worst_line_hz': row['worst_line_over_annex_hz']}
            for row in ref.levels if 'damage_weighted_over_annex_db' in row}
    over = {row['channel']: {
        f'{what}_{key}': row[f'{name}_{size}'] if size == 'hz' else _rounded(row[f'{name}_{size}'])
        for what, band, line in (
            ('sum', 'damage_weighted_over_equivalent', 'worst_line_over_equivalent'),
            ('annex', 'annex_over_equivalent', 'worst_line_annex_over_equivalent'))
        for key, name, size in (('over_the_band_db', band, 'db'),
                                ('at_the_worst_line_db', line, 'db'),
                                ('worst_line_hz', line, 'hz'))} | {'margin_asked_db': row['margin_db']}
            for row in ref.levels if 'annex_over_equivalent_db' in row}
    return {'damage_weighted_sum_over_annex': held,
            'over_the_damage_equivalent_level': over} if held else {}


def _alike(ref: rm.ReferenceMatrix) -> dict[str, Any]:
    """The same of the sum were it held as the annex's level is, which Suggest reads of a step
    (`_combination_for`): whether the sum itself is any higher, whatever the cap took off the
    average. Empty for any method but the annex's."""
    held = {row['channel']: _rounded(row['sum_held_alike_over_annex_db'])
            for row in ref.levels if 'sum_held_alike_over_annex_db' in row}
    return {'sum_held_alike_over_annex_db': held} if held else {}


def _held_words(ref: rm.ReferenceMatrix) -> str:
    """What held a level below what was asked for, in words: the annex's cap, or a sum's hold."""
    if ref.method != 'damage_weighted':
        return f'the {rm.CAP_DB:g} dB cap'
    return f'the hold at {rm.hold_of(ref.settings) or 0.0:g} dB above the highest measured level'


def _sum_excess(ref: rm.ReferenceMatrix, events: Sequence[Any]) -> dict[str, Any]:
    """What the damage-weighted sum of several events costs, as a step's quality holds it and the
    sheet prints it: the largest excess over the level that does the events' damage of any control,
    as it is delivered, after any hold and less the margin asked for, and with that margin. Empty for any other method, and for one event, which is not summed with another."""
    if ref.method != 'damage_weighted' or len(events) < 2:
        return {}
    over = {row['channel']: rm.excess_in_damage(row) for row in ref.levels
            if 'damage_weighted_over_equivalent_db' in row}
    if not over:
        return {}
    channel, most = max(over.items(), key=lambda each: each[1])
    least = min(over.values())
    of = next(row for row in ref.levels if row['channel'] == channel)
    margin, whole = float(of['margin_db']), float(of['damage_weighted_over_equivalent_db'])
    capped = [row['channel'] for row in ref.levels
              if row.get('held_by_overall_cap') or row.get('lines_held_by_cap')]
    return {'sum_excess': {
        'channel': channel, 'over_the_band_db': _rounded(most), 'least_db': _rounded(least),
        'controls': len(over), 'margin_asked_db': margin,
        'with_the_margin_db': _rounded(whole), 'held_by_cap': capped, 'words':
        f'{abs(most):.2f} dB {"under" if most < 0 else "over"} the level that does the events\' '
        f'damage at {channel}'
        + (f', the most of {count_of(len(over), "control")}' if len(over) > 1 else '')
        + ', over the band'
        + (f', after {_held_words(ref)}' if capped else '')
        + (f' and less the {margin:g} dB margin asked for: {abs(whole):.2f} dB '
           f'{"under" if whole < 0 else "over"} it with that margin' if margin else '')
        + f'. It is {rm.EXCESS_IS}'}}


def _excess_rows(held: Mapping[str, Any]) -> list[dict]:
    return [v.row('Excess of the sum', each['words'], None, 'info') for each in held.values()]


def _apart_view(ref: rm.ReferenceMatrix) -> list[dict]:
    return [v.table(title, ('Channel', *columns),
                    [[channel, *(f'{value:g}' for value in each.values())]
                     for channel, each in held.items()])
            for title, columns, held in zip(
                ('Damage-Weighted Sum over the Annex\'s Method',
                 'Over the Damage-Equivalent Level, Margin Included'),
                (('Over the Band [dB]', 'At the Worst Line [dB]', 'Worst Line [Hz]'),
                 ('Sum, Over the Band [dB]', 'Sum, Worst Line [dB]', 'Sum, Worst Line [Hz]',
                  'Annex, Over the Band [dB]', 'Annex, Worst Line [dB]',
                  'Annex, Worst Line [Hz]', 'Margin Asked [dB]')), _apart(ref).values(), strict=False)]


def _agreement(ref: rm.ReferenceMatrix) -> dict[str, Any]:
    """How far the records' phases agree, pair by pair, as a step's quality holds it: the mean
    resultant length, one where they are the same; empty for one record."""
    held = {' and '.join(row['pair']): {'lines_read': row['lines'], **({} if not row['lines'] else {
        'mean_resultant_length': round(row['mean'], 3),
        'least_resultant_length': round(row['least'], 3), 'least_at_hz': row['at_hz']})}
            for row in ref.phase_agreement}
    return {'phase_agreement': held} if held else {}


def _agreement_view(ref: rm.ReferenceMatrix) -> list[dict]:
    return [v.table('Agreement of the Records\' Phases',
                    ('Pair', 'Lines Read', 'Mean Resultant Length', 'Least', 'Least at [Hz]'),
                    [[pair, str(each['lines_read']),
                      *((f'{value:g}' for value in list(each.values())[1:])
                        if each['lines_read'] else ('not read',) * 3)]
                     for pair, each in held.items()])
            for held in _agreement(ref).values()]


def _events_counted(project: Any, params: Mapping[str, Any], records: Sequence[rm.RecordMatrix],
                    method: str, lines: np.ndarray) -> list[dict[str, Any]]:
    """The events the matrices were counted as, for a step's quality: each one's name, its time in
    service where known, its share of the average, or of the damage for a sum of damage over the
    `lines` of the reference, its matrices, and whether an event says it lists them."""
    if method == 'limit_rebuild':
        return []
    whose, _lasting = _events_known(project, params['derivation'], [r.label for r in records])
    out: dict[str, dict[str, Any]] = {}
    total = sum(r.weight for r in records)
    # a sum of damage weighs an event by the damage it does, and not by how long it lasts
    damage = rm.damage_shares(records, params['exponent'], lines) if method == 'damage_weighted' else {}
    for r in records:
        called = r.event or next(iter(whose.get(r.label, ())), '')
        held = out.setdefault(called, {'event': called, 'seconds': r.event_weight, 'share': 0.0,
                                       'matrices': [], 'listed': called in whose.get(r.label, ())})
        held['share'] = held['share'] + r.weight / total
        held['matrices'].append(r.label)
    for name, held in out.items():
        if name in damage:
            held['time_share'], held['share'] = held['share'], damage[name]['share']
            held['share_of'], held['damage_share_at'] = 'damage', damage[name]['by_channel']
    return list(out.values())


def _between(shares: Mapping[str, float]) -> str:
    """The range of an event's share of the damage over several controls, where they differ."""
    low, high = (100.0 * end(shares.values()) for end in (min, max))
    return f' (from {low:.3g} to {high:.3g} % at one channel)' if high - low > 0.5 else ''


def _events_row(counted: Sequence[Mapping[str, Any]], records: int) -> dict:
    """How many events were counted, and the weight of each, in a line of the result."""
    if not counted:
        return v.row('Events', f'Not weighed: a limit takes its {records} '
                               f'record{"s" * (records != 1)} alike', None, 'info')
    said = [(each['event'] or 'of no event known')
            + (f' ({len(each["matrices"])} matrices)' if len(each['matrices']) > 1 else '')
            + ('' if each['seconds'] is None else f', {lasting(each["seconds"])}')
            + (f', {100.0 * each["share"]:.3g} % of the damage'
               f'{_between(each["damage_share_at"])}' if each.get('share_of') == 'damage' else
               f', {100.0 * each["share"]:.3g} % of the average')
            + ('' if each['listed'] or not each['event'] else ', by that name alone: no event lists it')
            for each in counted]
    known = all(each['listed'] for each in counted) or all(
        each['seconds'] is not None for each in counted)
    return v.row('Events', f'{len(counted)} counted: ' + '; '.join(said), None,
                 'info' if known else 'warn')


def realizable_said(ref: rm.ReferenceMatrix) -> dict[str, Any]:
    """Whether a test could play the matrix as it is: `realizable`, the lines whose cross terms
    were repaired to make it so and the largest change of a coherence, and the same in `words`."""
    judged = ref.realizability()
    lines = np.unique(np.concatenate([each.frequencies for each in ref.repairs])
                      if ref.repairs else np.array([]))
    change = max((each.coherence_change for each in ref.repairs), default=0.0)
    if not judged.realizable:
        words = 'No: at some lines no motion has these levels, coherence and phase together'
    elif lines.size:
        words = (f'Yes, after a repair at {count_of(lines.size, "line")} (largest '
                 f'coherence change {change:.3g})')
    else:
        words = 'Yes'
    return {'realizable': bool(judged.realizable), 'lines_repaired': int(lines.size),
            'largest_coherence_change': round(float(change), 6), 'words': words}


def _realizable_row(said: Mapping[str, Any]) -> dict:
    return v.row('Realizable', said['words'], None, 'fail' if not said['realizable']
                 else 'warn' if said['lines_repaired'] else 'pass')


def margin_delivered(ref: rm.ReferenceMatrix, asked: float | None) -> dict[str, Any]:
    """The margin asked for and what each channel was given of it, over the band: over the
    damage-equivalent level where the records say what that is, else over the level with its
    compression and no margin. `least_db` and `least_at` are the least of any channel, `over` what
    it is over, `held_by_cap` the channels the annex's cap or a sum's hold held, and `words` a sentence. Empty for a method
    with no margin."""
    rows = [row for row in ref.levels if 'overall_change_db' in row and 'margin_db' in row]
    if asked is None or not rows:
        return {}
    key = 'annex_over_equivalent_db' if ref.method == 'annex' \
        else 'damage_weighted_over_equivalent_db'
    known = all(key in row for row in rows)
    given = {row['channel']: round(float(row[key] if known else
                                         row['overall_change_db'] - row['compression_db']), 3)
             for row in rows}
    held = [row['channel'] for row in rows
            if row.get('held_by_overall_cap') or row.get('lines_held_by_cap')]
    least = min(given, key=lambda channel: given[channel])
    over = 'the damage-equivalent level' if known else 'the level with no margin'
    apart = abs(given[least] - asked) > 0.005
    words = f'{asked:g} dB asked' + (
        f', {given[least]:.2f} dB delivered over {over} at {least}, the least of any channel'
        + (f': {_held_words(ref)} held {first_few(held)}' if held else '')
        if apart else ' and delivered')
    return {'margin': {'asked_db': float(asked), 'delivered_db': given, 'least_db': given[least],
                       'least_at': least, 'over': over, 'held_by_cap': held, 'words': words}}


def _margin_row(said: Mapping[str, Any]) -> list[dict]:
    return [v.row('Margin', each['words'], None,
                  'warn' if each['least_db'] < each['asked_db'] - 0.005 else 'info')
            for each in said.values()]


def _made_row(project: Any, added: str, read: Sequence[str]) -> list[dict]:
    rows = [v.row('Added', added, None, 'info')]
    if rests_on_simulated(project, added, *read):
        rows.append(v.row('Data', SIMULATED, None, 'warn'))
    return rows


# ---- 1. the reference matrix ------------------------------------------------------------------


def _cross_rules(params: Mapping[str, Any]) -> dict[str, Any]:
    return {'coherence_confidence': params['coherence_confidence'] or None,
            'coherence_floor': params['coherence_floor'],
            'cross_bands': _bands(params['cross_bands'], 'the bands of the cross terms') or None,
            'repair': params['repair']}


def _annex_rule(project: Any, params: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    """The annex method's settings, its compression within the factor of 4 on the density that
    holds on every path, and its cap lifted only as accepted; or those of the damage-weighted sum,
    which takes the same and a hold of its own (`_hold_rule`)."""
    for key, what in (('exponent', 'a fatigue exponent'), ('test_seconds', 'a time on test')):
        if not params[key] > 0:
            raise Needs(f'the annex\'s method needs {what} above zero; there is no default',
                        key)
    if not params['service_seconds'] > 0:
        raise Needs('the annex\'s method needs a time in service above zero, and the '
                    'environment records none for what is read here: type it, or list each '
                    'matrix as a source of its event', 'service_seconds')
    factor = exaggeration(params['service_seconds'] / params['test_seconds'], params['exponent'])
    if factor > CAP['asd'] * (1.0 + 1e-9):
        least = params['service_seconds'] / CAP['asd'] ** (params['exponent'] / 2.0)
        raise ValueError(f'the compression raises the density {factor:.3g} times, and no more '
                         f'than {CAP["asd"]:g} is taken; test for at least {lasting(least)}')
    return {'exponent': params['exponent'], 'service_seconds': params['service_seconds'],
            'test_seconds': params['test_seconds'], 'margin_db': params['margin_db'],
            **(_hold_rule(project, params, names) if _method_of(params) == 'damage_weighted' else
               {'accept_above_cap': _past_the_cap(project, params, names)})}


def _past_the_cap(project: Any, params: Mapping[str, Any], names: Sequence[str]) -> str:
    """Why a level may go past the 3 dB cap, as a person accepted it; '' where it may not."""
    if not params['lift_cap']:
        return ''
    held = _accepted(project, params, cap_acceptance(names), reason=True)
    return f'{held["text"].strip()} ({held["by"]})'


def _hold_rule(project: Any, params: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    """What a damage-weighted sum is held at: the figure entered, and nothing where it is blank.

    A step recorded before the hold was a figure has no `hold_db`. A replay fills a param its step
    does not have with the form's default, which is not what the step did, so the record itself is
    asked: such a sum was held at the annex's 3 dB, unless a person had accepted going past it, and
    is made again so."""
    replayed = being_replayed()
    recorded = params if replayed is None else replayed.record.steps[replayed.step]['params']
    if 'hold_db' in recorded:
        return {'hold_db': params['hold_db']}
    if recorded.get('lift_cap'):
        return {'accept_above_cap': _past_the_cap(project, params, names)}
    return {'hold_db': rm.hold_of(recorded)}


def _limit_rule(params: Mapping[str, Any]) -> dict[str, Any]:
    """The limit's settings, each given only what it reads."""
    statistic = params['statistic']
    out: dict[str, Any] = {'statistic': statistic, 'coverage': params['coverage']}
    if statistic in ('tolerance', 'distribution_free'):
        out['confidence'] = params['confidence']
    if statistic == 'mean_k':
        out['k'] = params['k']
    if statistic in ('tolerance', 'mean_k') and params['sigma_db'] > 0.0:
        out['sigma_db'] = params['sigma_db']
    return out


def build_annex(project: Any, params: Mapping[str, Any], bar: Ticker | None = None
                ) -> tuple[rm.ReferenceMatrix, list[rm.RecordMatrix], list[str]]:
    """The reference `project.derive_reference_matrix` makes, with the records read."""
    records, notes = _records(project, params)
    rule = _annex_rule(project, params, [r.label for r in records])
    return rm.derive(records, _method_of(params), band=_band(params, records), **rule,
                     ticker=bar, **_cross_rules(params)), records, notes


def build_limit(project: Any, params: Mapping[str, Any], bar: Ticker | None = None
                ) -> tuple[rm.ReferenceMatrix, list[rm.RecordMatrix], list[str]]:
    """The reference `project.derive_limit_rebuild` makes, with the records read."""
    records, notes = _records(project, params)
    return rm.derive_limit_rebuild(records, band=_band(params, records), **_limit_rule(params),
                                   ticker=bar, **_cross_rules(params)), records, notes


def _preset_of(params: Mapping[str, Any], method: str) -> list[tuple[str, str, dict[str, Any]]]:
    if method == 'annex':
        published = ('MIL-STD-810H Method 527.2 Annex E outline', OUTLINE, {
            'repair': 'reduced', 'cap_db': rm.CAP_DB})
    elif method == 'damage_weighted':
        published = ('Damage-Weighted Sum of the Records', TIME_FACTOR, {
            'combine_by': method, 'most_on_the_density': CAP['asd']})
    else:
        published = ('Limit rebuild: ' + PROPOSAL, '',
                     {key: params[key] for key in ('statistic', 'coverage', 'confidence')})
    return [published, _own(params, 'coherence_confidence')]


def _stated_for_many(method: str, params: Mapping[str, Any],
                     records: Sequence[rm.RecordMatrix]) -> list[SpecifyFinding]:
    """`stated_for_many` of a limit over matrices."""
    if method != 'limit_rebuild' or params['statistic'] != 'tolerance':
        return []
    return stated_for_many([each.label for each in records], len(records), params['sigma_db'])


def _reference(project: Any, params: dict[str, Any], op_id: str, method: str) -> list[dict]:
    params, joined = _with_events(project, _as_first_given(project, params, op_id))
    names = _sources(project, params)
    if method == 'annex':
        method = _method_of(params)
    params, exposed = ((params, []) if method == 'limit_rebuild'
                       else _with_exposures(project, params, names))
    params, told, left = _with_terms(project, params, names, method != 'limit_rebuild')
    params, from_stated = stated_band.filled_in(project, params, names)
    told = [*joined, *exposed, *told, *from_stated]
    bar = ticker(len(names) + 3)
    with step_of(project, op_id, params, 'combine',
                 {'source': names[:1], 'more': names[1:]}) as step:
        with core_refusals():
            ref, records, notes = (build_limit if method == 'limit_rebuild' else build_annex)(
                project, params, bar)
            spec = _marked(project, ref.to_specification(), names)
        bar.tick()
        counted, shared = _counted(project, params, records)
        notes = [*notes, *ref.notes, *told, *counted,
                 *_weighing(project, params, names, records)]
        findings = [*band_ends.shared(project, names)[1],
                    *_of_mapped(project, names, records, params['averages']),
                    *coherence(project, names, ref.channels, *_ends(ref)),
                    *_of_reference(ref, ', '.join(names), entered=_entered_by(params)), *shared, *left,
                    *_stated_for_many(method, params, records),
                    *stated_band.under_it(project, params['derivation'], names[0],
                                          _lines_kept(params, records), len(records)),
                    *under_the_range(spec, ', '.join(names))]
        name = of_several(project, names, {'annex': 'Reference Matrix',
                                'damage_weighted': 'Reference Matrix (Damage-Weighted)',
                                'limit_rebuild': 'Limit Rebuild (Proposed)'}[method],
                          params['derivation'])
        bar.tick()
        added = _added(project, name, spec, names[0])
        # the step keeps a fingerprint of each, which is remembered: taken here one by one, since
        # of a matrix of many controls each takes seconds
        for each in (*names, added):
            fingerprint.take(project[each], each)
            bar.tick()
        step.produced.append(added)
        step.note = f'{ref.standing}; cross terms: {ref.cross_terms}'
        events = _events_counted(project, params, records, method, ref.frequencies)
        excess = _sum_excess(ref, events)
        playable = realizable_said(ref)
        margin = margin_delivered(ref, None if method == 'limit_rebuild' else params['margin_db'])
        _quality(step, findings, notes, names[0], records, _adders(params, len(names)),
                 cross_terms=ref.cross_terms, **_shortfalls(ref), **_apart(ref), **_alike(ref), **excess,
                 **_agreement(ref), **margin, realizable=playable,
                 **({'one_record': names[0]} if len(names) == len(records) == 1 else {}),
                 **({'events_counted': events} if events else {}))
        _presets(step, *_preset_of(params, method))
    rows = [_realizable_row(playable), *_made_row(project, added, names),
            *_rests_on(project, names), _events_row(events, len(records)), *_margin_row(margin),
            v.row('Method', ref.standing, None, 'info' if ref.method == 'annex' else 'warn'),
            *_excess_rows(excess), v.row('Cross terms', ref.cross_terms, None, 'info')]
    return [v.reading(added, rows),
            *matrix_views(added + (', this project\'s own proposal' if ref.proposed else ''), ref),
            *_shortfall_view(ref), *_apart_view(ref), *_agreement_view(ref),
            *_said(findings, notes)]


def derive_reference_matrix(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.derive_reference_matrix`: the reference by the published outline
    (`core.reference_matrix.derive_annex`)."""
    return _reference(project, params, 'project.derive_reference_matrix', 'annex')


def suggest_combination(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """How to combine the records in `suggested`, and the reason (`_combination_for`); `value` is
    that, or the choice the form states, which stands. What is missing is said as the reason, and
    the choice left as it is."""
    stated = params.get('combine_by')
    for name in filter(None, (params.get('source'), params.get('derivation'))):
        if name not in project:
            raise refused(f'the project has no object {name!r}')
    said = _combination_for(project, params)
    if said is None:
        return {'value': stated or '', 'suggested': None, 'reason':
                'Left as it is. ' + ' and '.join(filter(None, (
                    '' if params.get('source') or params.get('combine_events')
                    else 'Name the matrices',
                    '' if params.get('exponent') else 'give the fatigue exponent'))).capitalize()
                + ' first: whether the average is low in damage depends on both.'}
    return _stands(stated, said)


def _combination_for(project: Any, params: Mapping[str, Any]) -> dict[str, Any] | None:
    """How to combine the records, for a form's values, and the reason: by their damage-weighted
    sum where the annex's average is found low in damage (`average_low_in_damage`), else by the
    annex's average. Without an exponent in the form, the last reference the derivation made says
    whether it was; None where neither says. Nothing is applied."""
    if not (params.get('source') or params.get('combine_events')) or not params.get('exponent'):
        steps = project[params['derivation']].steps if params.get('derivation') else ()
        step = next((each for each in reversed(steps) if each['operation'] in (
            'project.derive_reference_matrix', 'project.derive_table_reference')), {})
        low = [each for entry in step.get('quality', ()) for each in entry.get('findings', ())
               if each['kind'] == 'average_low_in_damage'
               and not each['details']['where'].get('event')]
        if not low:
            return None
        worst = max(low, key=lambda each: each['measured'])
        apart = next((entry['damage_weighted_sum_over_annex'] for entry in step['quality']
                      if 'damage_weighted_sum_over_annex' in entry), {})
        over_db = apart.get(worst['channel_name'], {}).get('over_the_band_db')
        # a step made when every sum was held has the one figure, which is of both held
        alike = next((entry['sum_held_alike_over_annex_db'] for entry in step['quality']
                      if 'sum_held_alike_over_annex_db' in entry), {}).get(worst['channel_name'], over_db)
        if alike is not None and alike < _NO_HIGHER_DB:
            return {'value': 'annex', 'reason': _why_not_summed(
                worst['measured'], worst['channel_name'], worst['details']['size']['over'], over_db)}
        return {'value': 'damage_weighted', 'reason': _why_summed(
            worst['measured'], worst['channel_name'], worst['details']['size']['over'])}
    form = {'more': '', 'quantity': QUANTITY.default, 'weights': '', 'adders': '', 'averages': '',
            'events': '', 'low': 0.0, 'high': 0.0, 'derivation': '', 'service_seconds': 0.0,
            'test_seconds': 0.0, **{key: value for key, value in params.items()
                                    if value not in (None, '')}}
    form, _joined = _with_events(project, Resolved({'source': '', **form}))
    names = _sources(project, form)
    given, _said = _with_exposures(project, Resolved({**form, 'combine_by': 'annex',
                                                      'method': 'annex'}), names)
    given, _told, _left = _with_terms(project, given, names)
    with core_refusals():
        records, _notes = _records(project, given)
        # the times say nothing of the finding, and with neither the average is taken as it is
        times = (form['service_seconds'], form['test_seconds'])
        service, test = times if all(times) else (1.0, 1.0)
        ref = rm.derive_annex(records, exponent=form['exponent'], service_seconds=service,
                              test_seconds=test, margin_db=0.0, band=_band(given, records))
    low = [each for each in ref.findings if each['kind'] == 'average_low_in_damage']
    if not low:
        several = rm.events_of(records) >= rm.AVERAGE_EVENTS
        return {'value': 'annex', 'reason': 'The annex\'s time-weighted average is not low in '
                'damage on these records at this exponent, at each control taken alone, by more than '
                f'the size a look is asked for ({rm.SHORTFALL_LOOK_DB:g} dB over the band).'
                + (f' {rm.AVERAGE_ALIKE}.' if several else '')}
    worst = max(low, key=lambda each: each['size']['shortfall_db'])
    row = next(each for each in ref.levels if each['channel'] == worst['where']['channel'])
    if row['sum_held_alike_over_annex_db'] < _NO_HIGHER_DB:
        return {'value': 'annex', 'reason': _why_not_summed(
            worst['size']['shortfall_db'], row['channel'], worst['size']['over'],
            row['damage_weighted_over_annex_db'])}
    return {'value': 'damage_weighted', 'reason': _why_summed(
        worst['size']['shortfall_db'], row['channel'], worst['size']['over'])
        + f' On that channel it is {row["damage_weighted_over_annex_db"]:.2f} dB over the annex\'s '
          'level over the band.'}


#: under this the damage-weighted sum gives no more than the annex's average, as rounded for a step,
#: both held to the annex's cap
_NO_HIGHER_DB = 0.005


def _why_not_summed(low_db: float, channel: str, over: str, sum_db: float) -> str:
    low = (f'The annex\'s time-weighted average reads {low_db:.2f} dB low in damage at {channel}, '
           f'over {over}, but ')
    if sum_db < _NO_HIGHER_DB:
        return (low + 'the damage-weighted sum is no higher there: it averages the records '
                'of one event too. Add margin, or derive the loud records on their own.')
    return (low + f'held at the annex\'s {rm.CAP_DB:g} dB cap the damage-weighted sum would be no higher '
            f'there. Not held, as it is made unless you enter a hold, it is {sum_db:.2f} dB higher over the '
            'band: choose it where too low a test is the worse error.')


def _why_summed(low_db: float, channel: str, over: str) -> str:
    return (f'The annex\'s time-weighted average reads {low_db:.2f} dB low in damage at {channel}, '
            f'over {over}, because the records differ in level. ' + rm.DAMAGE_WEIGHTED + '.')


def derive_limit_rebuild(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.derive_limit_rebuild`: a statistical limit for the levels and the averaged
    coherence and phase (`core.reference_matrix.derive_limit_rebuild`), this project's own
    proposal."""
    return _reference(project, params, 'project.derive_limit_rebuild', 'limit_rebuild')


# ---- levels alone ---------------------------------------------------------------------------

LEVELS = Param('source', 'Levels', 'enum', options_from='objects:psd|specification')
# what each assumes, needs and is for, in the words of the guide (`docs/specify.md`, "When only
# levels exist"); the order is no ranking
CROSS = Param('cross', 'Cross terms (choose one: none is filled in, since the choice changes the '
              'test)', 'enum', options=(
    Option('none', 'None: levels only', compared=(
        'Nothing of how the channels move together. Every coherence is zero.',
        'The levels alone.',
        'Nothing is known of the setup, or the test sets the cross terms itself.')),
    Option('independent_drives', 'Independent drives', compared=(
        'The field moved the article as uncorrelated drives of this setup would.',
        'FRFs from the drives to the channels, measured or modeled, on the lines of the levels.',
        ('You have the FRFs. It is the standard\'s method. Where these drives cannot give the '
         'levels, the nearest drives\' cross terms are kept and the miss is said.'))),
    Option('minimum_drive', 'Minimum drive (this project\'s own form)', compared=(
        'The drives may be correlated, and the least total drive power is what is wanted.',
        'The same FRFs, with the drives in comparable units.',
        'Drive is short. Its coherence and phase hold for those FRFs alone.')),
    Option('buzz_test', 'Buzz test (the laboratory\'s own low-level run)', compared=(
        'The coherence and phase of a low-level run in the laboratory are those wanted.',
        'The matrix measured in that run, or the FRFs with a density for each drive.',
        'The article is on the laboratory\'s mounting and that mounting is like the field\'s.')),
    Option('measured', 'Measured (of a matrix you name, such as the field records\')', compared=(
        'The coherence and phase of the field are those wanted, under levels shaped since.',
        'A matrix on the lines of the levels: a record\'s, or one derived from them all.',
        ('The levels were shaped, or tones were lifted off them, and the records had cross terms. '
         'At a tone\'s own lines they are the tone\'s.'))),
    Option('constant', 'Constant coherence and phase, as you enter them', compared=(
        'One coherence and one phase hold for every pair at every line.',
        'A coherence from 0 to 1, and a phase.',
        ('A specification states them. Three channels or more may have no motion with them, and '
         'the nearest that has one is then taken and said.')))),
    suggest='project.suggest_cross_terms')
COHERENCE = Param('coherence', 'Coherence of every pair, 0 to 1', 'number', default=0.0, min=0.0,
                  max=1.0, shown_with=('cross', 'constant'))
PHASE = Param('phase_deg', 'Phase of the later channel of a pair against the earlier', 'number',
              default=0.0, unit='deg', min=-180.0, max=180.0, shown_with=('cross', 'constant'))
# shown whatever the cross terms: two fills read them, and so does Suggest
FRFS = Param('frfs', 'FRFs, drives to channels (for a fill by drives)', 'enum', default='',
             options_from='objects:frf',
             required_when='the cross terms are worked out from the drives')
LOW_LEVEL = Param('low_level', 'Low-level run, as measured (for the buzz test, in place of FRFs)',
                  'enum', default='', options_from='objects:psd|specification')
LOW_LEVEL_ORIGIN = replace(ORIGIN, name='low_level_origin', label='Origin of the low-level run, where '
                           'it does not say', shown_with=('cross', 'buzz_test'))
MEASURED = Param('measured', 'Measured matrix the cross terms are of', 'enum', default='',
                 options_from='objects:psd|specification', shown_with=('cross', 'measured'),
                 required_when='the cross terms are the measured ones')
DRIVE_LEVELS = Param('drive_levels', 'Density of each drive in the low-level run (blank: equal)',
                     'string', default='', shown_with=('cross', 'buzz_test'), reads=(
                         'each in its drive\'s own unit squared per Hz, as the FRFs have the '
                         'drive; only their ratios count'))
UNMET = Param('unmet', 'Where the drives cannot give the levels', 'enum', default='',
              options=(Option('', 'As the fill has it: independent drives, the nearest; '
                                  'minimum drive, none'),
                       Option('none', 'No cross terms there'),
                       Option('approximate', 'The nearest drives\'')))
#: the fills read from the FRFs, and what each is called in the name of what it makes
_BY_DRIVES = {'independent_drives': 'Independent Drives', 'minimum_drive': 'Minimum Drive'}


#: every fill's name in the name of what it makes
_CALLED = {**_BY_DRIVES, 'buzz_test': 'Buzz Test', 'measured': 'Measured Cross Terms',
           'constant': 'Constant Coherence'}


def _with_unmet(params: Resolved) -> Resolved:
    """The params with what is done where the drives cannot give the levels written out, so that
    the step holds it and a replay does the same whatever the default is by then. A step replayed
    that holds none was recorded under the first default, no cross terms there."""
    if params['unmet']:
        return params
    nearest = params['cross'] == 'independent_drives' and being_replayed() is None
    return Resolved({**params, 'unmet': 'approximate' if nearest else 'none'},
                    params.given - {'unmet'})


def _lines_of(data: Any, name: str, frequency: np.ndarray, what: str) -> np.ndarray:
    """Where the lines given are among an object's; one it does not hold is refused."""
    f = np.asarray(data.abscissa, dtype=float)
    at = np.clip(np.searchsorted(f, frequency - 1e-9 * np.abs(frequency)), 0, len(f) - 1)
    if not np.allclose(f[at], frequency, rtol=1e-6, atol=1e-9):
        off = frequency[~np.isclose(f[at], frequency, rtol=1e-6, atol=1e-9)][0]
        raise ValueError(f'{name} has no line at {hertz(off)}; the {what} and the levels have to '
                         f'be '
                         'on one set of lines')
    return at


def _lab_frfs(project: Any, name: str, rows: Sequence[str] | None, frequency: np.ndarray,
              quantity: str) -> tuple[np.ndarray, list[str], list[str]]:
    """(FRFs, rows, drives) of an object on the lines given, lines x rows x drives, in `UNITS`
    per SI of the drive, at the DOFs `rows` in their order or at every one of the quantity. A line
    or a row it does not hold is refused, since nothing here is interpolated."""
    from hertzforge.core.matrix_checks import frf_matrix

    outs, into, matrix, filled = frf_matrix(project[name])
    at = _lines_of(project[name], name, frequency, 'FRFs')
    held = [dof for dof, out in outs if out == quantity]
    rows = held if rows is None else list(rows)
    missing = [dof for dof in rows if dof not in held]
    if missing:
        raise ValueError(f'{name} has no {quantity} response at {", ".join(missing)}')
    pick = [outs.index((dof, quantity)) for dof in rows]
    if not filled[pick].all():
        raise ValueError(f'{name} does not hold an FRF from every drive to every channel')
    return matrix[at][:, pick] / si_factor(UNITS[quantity]), rows, [dof for dof, _q in into]


def _low_level(project: Any, name: str, channels: Sequence[str], frequency: np.ndarray,
               quantity: str, what: str = 'low-level run') -> tuple[np.ndarray, list[str]]:
    """(matrix lines x channels x channels, notes) of a measured low-level run on the lines and at
    the channels of the levels. A line or a channel it does not hold is refused, as an FRF's is:
    nothing here is interpolated."""
    dofs, matrix, notes = _square(project[name], name, quantity)
    missing = [dof for dof in channels if dof not in dofs]
    if missing:
        raise ValueError(f'{name} has no response at {", ".join(missing)}')
    at = _lines_of(project[name], name, frequency, what)
    pick = [dofs.index(dof) for dof in channels]
    return matrix[np.ix_(at, pick, pick)], notes


def _levels_alone(project: Any, params: Mapping[str, Any]
                  ) -> tuple[np.ndarray, np.ndarray, list[str], list[str]]:
    """(lines, levels lines x channels in `UNITS`, channels, notes) of the levels named."""
    from hertzforge.core.data import autospectrum

    name, quantity = params['source'], params['quantity']
    data = project[name]
    rows = [i for i in range(data.num_records) if autospectrum(data, i)
            and data.known_dim(i) == f'{quantity}**2/frequency']
    channels = [str(data.response_dof[i]) for i in rows]
    if len(rows) < 2:
        raise ValueError(f'{name} holds {count_of(len(rows), "level")} of {quantity}, and a '
                         f'reference '
                         'matrix is of several channels')
    f = np.asarray(data.abscissa, dtype=float)
    levels = np.real(np.asarray(data.ordinate)[rows]).T / si_factor(UNITS[quantity]) ** 2
    levels = levels * db_ratio(_adders(params, 1)[0], what='an uncertainty')
    # 0 Hz, and the lines outside a specification's band, hold no level on any channel
    keep = (f > 0) & (levels > 0).any(axis=1) & band_ends.ends_of(project, name).keep
    if params['high'] and not params['low'] < params['high']:
        raise Needs(f'the band is from {hertz(params["low"], params["high"])}; type the '
                    'lower frequency first', 'low')
    if params['low'] or params['high']:
        keep &= (f >= params['low']) & (f <= (params['high'] or np.inf))
    if keep.sum() < 2:
        raise ValueError(f'{name} has fewer than two lines with a level in the band')
    notes = [] if len(rows) == data.num_records else [
        f'only the levels of {name} are read; its cross terms are not used']
    return f[keep], levels[keep], channels, notes


def _beside(params: Mapping[str, Any]) -> list[str]:
    """What a fill reads beside the levels: the FRFs, or the low-level run."""
    keys = {'buzz_test': ('frfs', 'low_level'), 'measured': ('measured',)}.get(
        params['cross'], ('frfs',) if params['cross'] in _BY_DRIVES else ())
    return [params[key] for key in keys if params.get(key)]


def drive_estimate(cross: str, read: str, name: str, drive_levels: Sequence[float] = ()
                   ) -> dict[str, Any]:
    """What the cross terms of a fill by drives or the buzz test rest on, as a step's quality holds
    it and the sheet prints it: `read`, what it is in words, by `name`, and the drive levels taken
    with it. How well either fill does depends on it."""
    if cross == 'buzz_test' and read.startswith(('the low-level run', 'the field matrix')):
        taken: Any = 'as_measured'
        said = f'{read} {name} as measured, with the drives as they were in it'
    elif cross == 'buzz_test':
        taken = [float(each) for each in drive_levels] or 'equal'
        said = f'{read}, with uncorrelated drives taken ' + (
            'as equal' if taken == 'equal' else
            f'at densities of {", ".join(f"{each:.4g}" for each in taken)}')
    else:
        taken = 'solved'
        said = f'{read}, with ' + ('uncorrelated drives solved from the levels'
                                   if cross == 'independent_drives' else
                                   'the drives solved from the levels for the least total power')
    return {'drive_estimate': {'read': [name], 'drive_levels': taken, 'words': said}}


def _estimate_of(params: Mapping[str, Any], field: Sequence[str] = ()) -> dict[str, Any]:
    """`drive_estimate` of a Reference from Levels; empty for a fill that reads no drives."""
    cross = params['cross']
    if not _beside(params) or cross == 'measured':
        return {}
    if cross == 'buzz_test' and params['low_level']:
        return drive_estimate(cross, 'the field matrix' if field else 'the low-level run',
                              params['low_level'])
    typed = params['drive_levels'].strip() if cross == 'buzz_test' else ''
    return drive_estimate(cross, f'the FRFs {params["frfs"]}', params['frfs'],
                          parse_numbers(typed, 'drive levels') if typed else ())


def _estimate_rows(held: Mapping[str, Any]) -> list[dict]:
    return [v.row('Drive estimate', each['words'], None, 'info') for each in held.values()]


def _labels_of(project: Any, params: Mapping[str, Any]) -> list[str | None]:
    """The label of the levels and of each object read beside them: its own, or for the low-level
    run the origin stated of it, which is refused where no run is read."""
    origin, beside = params.get('low_level_origin') or '', _beside(params)
    run = params.get('low_level') if params['cross'] == 'buzz_test' else ''
    if origin and not run:
        raise ValueError('an origin is stated of the low-level run, and no low-level run is read')
    return [_source_of(project, params['source']), *(
        stated_label(each, project[each], origin) if each == run else _source_of(project, each)
        for each in beside)]


def build_levels(project: Any, params: Mapping[str, Any]
                 ) -> tuple[rm.ReferenceMatrix, list[rm.RecordMatrix], list[str]]:
    """The reference `project.reference_from_levels` makes; it reads no record matrices."""
    name, quantity, cross = params['source'], params['quantity'], params['cross']
    f, levels, channels, notes = _levels_alone(project, params)
    # before a person is asked to accept anything of them
    rm.check_levels(levels)
    given: dict[str, Any] = {}
    if cross in _BY_DRIVES:
        if not params['frfs']:
            raise Needs(f'{_BY_DRIVES[cross].lower()}: these cross terms need the FRFs from '
                        'the drives to the channels', 'frfs')
        # a step that holds none was recorded when no cross terms was the default
        unmet = params.get('unmet') or 'none'
        if unmet == 'approximate' and cross != 'independent_drives':
            _accepted(project, params, approximate_acceptance(name, cross))
        given = {'frf': _lab_frfs(project, params['frfs'], channels, f, quantity)[0],
                 'unmet': unmet}
    if cross == 'buzz_test':
        # a step recorded before the buzz test holds neither, and is not one
        if params['frfs']:
            given['frf'] = _lab_frfs(project, params['frfs'], channels, f, quantity)[0]
        if params['low_level']:
            given['low_level'], more = _low_level(project, params['low_level'], channels, f,
                                                  quantity)
            notes = [*notes, *more]
        if params['drive_levels'].strip():
            given['drive_levels'] = parse_numbers(params['drive_levels'], 'drive levels')
    if cross == 'measured':
        if not params['measured']:
            raise Needs('name the matrix the cross terms are measured in', 'measured')
        given['low_level'], more = _low_level(project, params['measured'], channels, f, quantity,
                                              'measured matrix')
        notes = [*notes, *more]
    if cross == 'constant':
        given = {'coherence': params['coherence'], 'phase_deg': params['phase_deg']}
    sources = _labels_of(project, params)
    ref = rm.from_levels(f, levels, channels, cross=cross,
                         unit=UNITS[quantity], sources=sources, **given)
    if cross == 'measured':
        ref = replace(ref, cross_terms=ref.cross_terms.replace(
            'the measured matrix named', params['measured']))
    return ref, [], notes


#: what Suggest says of the buzz test where it is at hand
_BUZZ_AT_HAND = ('The buzz test takes coherence and phase from {} and meets the levels exactly: '
                 + rm.BUZZ_HOLDS + '.')
_CASE = ' Which does best depends on the case. ' + rm.FILLS_ARE + '.'


def _stands(stated: Any, said: dict[str, Any]) -> dict[str, Any]:
    """What Suggest answers where the form states a choice already: that choice, which a suggestion
    never changes, with what is suggested and why beside it; None is suggested where nothing can be."""
    out = {**said, 'suggested': said['value'], 'value': said['value'] or ''}
    if stated in (None, '', said['value']):
        return out
    return {**out, 'value': stated, 'reason': 'Kept as you chose it. ' + said['reason']}


def suggest_cross_terms(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """The fill Suggest offers for `project.reference_from_levels` in `suggested`, and the reason
    (`_cross_terms_for`); `value` is that, or the choice the form states, which stands."""
    return _stands(params.get('cross'), _cross_terms_for(project, params))


def _cross_terms_for(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """The fill Suggest offers for `project.reference_from_levels`, and the reason, as the project
    reads its simulated results (`rm.CROSS_READING`): with a measured low-level run the buzz test,
    else `_suggest_by_drives`'s, with the buzz test through the FRFs offered beside it in words. The
    fills are named in the same order in every answer, which is no ranking: which does best depends
    on the case. Nothing is applied."""
    run = params.get('low_level')
    if run and run not in project:
        raise refused(f'the project has no object {run!r}')
    if not run or not params.get('source'):
        said = _suggest_by_drives(project, params)
        return said if not params.get('frfs') else {**said, 'reason': (
            said['reason'] + ' ' + _BUZZ_AT_HAND.format('the response to equal drives')
            + ' The order they are named in is no ranking.' + _CASE)}
    given = {'quantity': QUANTITY.default, 'adders': '', 'low': 0.0, 'high': 0.0,
             **{key: value for key, value in params.items() if value not in (None, '')}}
    if given['source'] not in project:
        raise refused(f'the project has no object {given["source"]!r}')
    with core_refusals():
        f, _levels, channels, _notes = _levels_alone(project, given)
        matrix, _notes = _low_level(project, run, channels, f, given['quantity'])
        rm.buzz_test_coherency(f, channels, low_level=matrix)
    offered = _BUZZ_AT_HAND.format('the low-level run named') + _CASE + ' ' + rm.CROSS_READING
    if params.get('frfs'):
        offered += (' It reads one of the two, the run or the FRFs: leave the FRFs out to use the '
                    'run as measured.')
    return {'value': 'buzz_test', 'reason': offered}


def _suggest_by_drives(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """The fill of the setup's own drives, and the reason: the least drive, where any drives give
    the levels, with the lines independent drives, the standard's method, give them at beside it.
    Nothing is suggested with no FRFs, or where no drives give the levels at any line: a matrix is
    never completed with zero by default. Nothing is applied."""
    if not params.get('source'):
        raise refused('Name the levels first: the cross terms are suggested from them.',
                      detail=of_param('source'))
    for key in ('source', 'frfs'):
        if params.get(key) and params[key] not in project:
            raise refused(f'the project has no object {params[key]!r}')
    if not params.get('frfs'):
        return {'value': None, 'reason': 'No low-level run and no FRFs are named, and levels alone '
                'say nothing of coherence and phase. Name a measured low-level run, or the FRFs from '
                'the drives to the channels, to fill the cross terms from the setup. '
                + rm.CROSS_READING}
    given = {'quantity': QUANTITY.default, 'adders': '', 'low': 0.0, 'high': 0.0,
             **{key: value for key, value in params.items() if value not in (None, '')}}
    with core_refusals():
        f, levels, channels, _notes = _levels_alone(project, given)
        frf = _lab_frfs(project, given['frfs'], channels, f, given['quantity'])[0]
        _c, power, error = rm.independent_drive_coherency(levels, frf)
        apart = np.abs(error).max(axis=1) <= rm.LEVELS_MET_DB
        _c, drives, error = rm.minimum_drive_coherency(levels, frf)
        least = np.abs(error).max(axis=1) <= rm.LEVELS_MET_DB
    if not least.any() and not apart.any():
        return {'value': None, 'reason': 'No drives of this setup give the levels at any line, '
                'so cross terms from its drives would be approximate. Independent drives chosen by name keep '
                'the nearest drives\' and say how far the levels are missed.'}
    lines = count_of(f.size, 'line')
    at = 'every line' if least.all() else f'{least.sum()} of {lines}'
    said = [f'Minimum drive, whose drives may be correlated, gives the levels at {at}.']
    if not least.all():
        said.append('On the others it has no cross terms unless a person accepts the nearest.')
    if apart.any():
        saved = float(np.median(10.0 * np.log10(
            power.sum(axis=1) / np.real(np.einsum('kii->k', drives)))[apart]))
        at = 'every line' if apart.all() else f'{apart.sum()} of {lines}'
        said.append(f'Independent drives, the standard\'s method, give them at {at}, where the '
                    f'minimum drive takes {max(saved, 0.0):.2f} dB less total drive power at the '
                    'median line.')
    else:
        said.append('Independent drives, the standard\'s method, give them at none.')
    if not apart.all():
        said.append('With independent drives the nearest independent drives\' cross terms are kept '
                    'on the lines they miss, and the levels stand as given.')
    return {'value': 'minimum_drive', 'reason': ' '.join(said) + ' The least drive\'s coherence and '
            'phase hold for these FRFs alone. ' + rm.CROSS_READING}


def _field_run(project: Any, params: Mapping[str, Any]) -> list[str]:
    """The events whose field records the matrix given as the low-level run is of; none for a run
    of the laboratory's own."""
    if params['cross'] != 'buzz_test' or not params['low_level'] or not params['derivation']:
        return []
    called, life, _record = _life_of(project, params['derivation'])
    return [] if life is None else [
        _plain(each) for each in field_events_of(project, called, params['low_level'])]


def reference_from_levels(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.reference_from_levels`: a reference where only levels are known, its cross terms
    none, or those of independent drives, of the least drive or of the buzz test
    (`core.reference_matrix.from_levels`)."""
    name = params['source']
    cross = params['cross']
    independent, by_drives = cross == 'independent_drives', cross in _BY_DRIVES
    beside = _beside(params)
    params, told, _left = _with_terms(project, _with_unmet(params), [name])
    with step_of(project, 'project.reference_from_levels', params, 'combine',
                 {'source': [name], **({'measured': beside} if cross == 'measured' else
                                       {'frfs': beside} if cross != 'buzz_test' else {
                     key: [params[key]] if params[key] else [] for key in ('frfs', 'low_level')
                 })}) as step:
        with core_refusals():
            _room(project, [name], 'Making a reference of', (0.0, 5.0))
            ref, _records_read, notes = build_levels(project, params)
            if cross == 'buzz_test' and params['low_level_origin']:
                step.labels['low_level'] = stated_label(
                    params['low_level'], project[params['low_level']], params['low_level_origin'])
            spec = _marked(project, ref.to_specification(), [name, *beside])
        field = _field_run(project, params)
        if field:
            whose = f'{params["low_level"]}, which is of the field records of {" and ".join(field)}'
            ref = replace(ref, cross_terms=f'the coherence and phase of {whose}')
            told = [*told, (f'{whose}, was given as the low-level run of the laboratory. Its '
                            'coherence and phase are the field\'s: choose Measured in Cross terms '
                            'to have the step record it as that')]
        notes = [*notes, *ref.notes, *told]
        findings = _of_reference(ref, name, params['cross'])
        mapped = _of_mapped(project, [name, *beside])
        if params['unmet'] == 'approximate' and by_drives and (
                not independent or _is_accepted(project, params, approximate_acceptance(name))):
            # a person accepted them; the least drive's were accepted before it ran, or it would not have
            taken = 'accept_approximate' if independent else 'accept_by_name'
            findings = [each if independent and not each.person_only else SpecifyFinding.from_dict({
                **each.as_dict(), **({'severity': 'look'} if independent else {}),
                'default_action': taken,
                'actions': tuple(a for a in ('none_there', *each.actions)
                                 if a != taken), 'person_only': False})
                for each in findings]
        added = _added(project, after(name, f'Reference ({_CALLED.get(cross, "Levels Only")})'),
                       spec, name)
        step.produced.append(added)
        step.note = f'cross terms: {ref.cross_terms}'
        findings = [*band_ends.shared(project, [name])[1], *mapped, *findings,
                    *under_the_range(spec, name)]
        playable, estimate = realizable_said(ref), _estimate_of(params, field)
        _quality(step, findings, notes, name, cross_terms=ref.cross_terms, realizable=playable,
                 **estimate,
                 **({'low_level_run' if cross == 'buzz_test' else 'entered': dict(ref.settings)}
                    if ref.settings else {}),
                 applied=applied(uncertainty_db=_adders(params, 1)[0]))
        _presets(step, ('MIL-STD-810H Method 527.2 Annex E independent drives', INDEPENDENT,
                        {'cross': 'independent_drives'}) if independent else
                 ('Buzz test', BUZZ, {'cross': cross}) if cross == 'buzz_test' else
                 _own(params, 'cross'))
    rows = [_realizable_row(playable), *_made_row(project, added, [name, *beside]),
            *_rests_on(project, [name, *beside]),
            v.row('Cross terms', ref.cross_terms, None, 'info'), *_estimate_rows(estimate)]
    return [v.reading(added, rows), *matrix_views(added, ref), *_said(findings, notes)]


# ---- 2. table coordinates -------------------------------------------------------------------

GEOMETRY = Param('geometry', 'Geometry of the sensors', 'enum', options_from='objects:geometry')
#: none where the source is the interface's own motions, which name no node
_IF_SENSORS = replace(GEOMETRY, label='Geometry of the sensors (blank: the source is a component\'s '
                      'own interface motions)', default='',
                      required_when='the source is of sensors')
POINT = Param('reference_point', 'Reference point (x, y, z; blank: the centroid of the control '
              'points, which the preview gives)', 'string', default='', length=True, reads=(
    'bare coordinates are in the project\'s display unit of length, in unless `units.system` has '
    'set another, or are the geometry\'s own numbers where its units are not defined; or type '
    'the unit, "0, -73, 38.1 mm"'))
PRESET = Param('states', 'Motions', 'enum', options=(
    Option('3dof', '3-DOF: X, Y, Z specified, rotations free'),
    Option('6dof', '6-DOF: all specified')))
STATES = tuple(
    Param(f'state_{m.lower()}', m, 'enum', default='', options=(
        Option('', 'As chosen above'), Option('specified', 'Specified'),
        Option('limited', 'Limited'), Option('free', 'Free'))) for m in tc.MOTIONS)
#: how the level of a motion is said where it is not a number
_FROM_DATA, _ZERO = ('', 'data', 'from the data'), 'zero'
LEVELS_SET = tuple(
    Param(f'level_{m.lower()}', f'Level of {m} (blank: from the data; "zero"; or a level)',
          'string', default='', reads=(
              'one level for every line, or "Hz: level" breakpoints apart by semicolons, '
              'straight lines between them on log axes, held flat outside them; a bare level is in '
              + ('(g/m)²/Hz, or (rad/s²)²/Hz with the rotations in rad/s²' if m.startswith('R')
                 else 'g²/Hz') + ', whatever the project displays')) for m in tc.MOTIONS)
CEILINGS = Param('ceilings', 'Ceilings of limited motions ("RX: 0.01"; blank: as derived)',
                 'string', default='', reads=(
                     'a bare number is in g²/Hz for X, Y and Z, and in (g/m)²/Hz for RX, RY and '
                     'RZ, or (rad/s²)²/Hz with the rotations in rad/s², whatever the project '
                     'displays; or type the unit, "RX: 0.01 (g/m)^2/Hz"'))
ROTATIONS = Param('rotations', 'Rotations', 'enum', default='sensor', options=(
    Option('sensor', 'In g per meter'), Option('rad/s**2', 'In rad/s²')))
RIGID = Param('rigid_share', 'Rigid share asked for', 'number',
              default=1.0 - tc.RESIDUAL_THRESHOLD, min=0.5, max=0.999, step=0.01)
CONDITION = Param('condition_limit', 'Condition number, at most', 'number',
                  default=tc.CONDITION_LIMIT, min=1.0, max=tc.CONDITION_LIMIT, step=1.0)
POOR = Param('accept_motions', 'Poorly resolved motions to specify, as accepted ("RX, RY")',
             'string', default='')
METHOD = Param('method', 'Levels', 'enum', default='annex', options=(
    Option('annex', 'Exponent, times and margin (the annex\'s, or a damage-weighted sum)'),
    Option('limit_rebuild', 'Limit rebuild (this project\'s own proposal)')))
#: the annex's settings where the method may be the other: no value stands for one not given
_COMBINE_IF_ANNEX = replace(COMBINE_BY, shown_with=('method', 'annex'))
_IF_ANNEX = tuple(Param(p.name, p.label, p.type, unit=p.unit, min=0.0, max=p.max, step=p.step,
                        default=0.0, shown_with=('method', 'annex'))
                  for p in (EXPONENT, SERVICE, TEST, MARGIN))


def _geometry(project: Any, name: str, dofs: Sequence[str], point: str) -> tc.RigidGeometry:
    """Where each sensor is and the way it points, from the geometry its DOFs name."""
    from hertzforge.drawing.viz.geometry import dof_arrow_vectors

    geometry = project[name]
    if not geometry.units_defined:
        raise ValueError(f'{name} has no declared length unit; declare it first')
    if any('R' in dof.upper() for dof in dofs):
        raise ValueError('a rotational DOF is not a sensor on a rigid part here')
    hits = dof_arrow_vectors(geometry, dofs)
    lost = [dof for dof, hit in zip(dofs, hits, strict=True) if hit is None]
    if lost:
        raise ValueError(f'{name} does not place {", ".join(lost)}')
    if not point.strip():
        point = _centroid(geometry, hits)
    at = parse_numbers(point, 'the reference point')
    if len(at) != 3:
        raise ValueError('the reference point is three numbers: x, y, z')
    xyz = np.asarray(geometry.node_xyz, dtype=float).reshape(-1, 3)
    return tc.RigidGeometry(
        tuple(tc.Sensor(dof, tuple(xyz[hit[0]]), tuple(hit[1]))
              for dof, hit in zip(dofs, hits, strict=True)),
        (at[0], at[1], at[2]), UNITS['acceleration'], 'm')


def _point_said(text: str) -> str:
    """A reference point, 'x, y, z' in meters, as a sentence says it."""
    return ', '.join(f'{axis} {digits(float(each))} m' for axis, each in zip(
        'XYZ', text.split(','), strict=True))


def _centroid(geometry: Any, hits: Sequence[Any]) -> str:
    """The middle of the control points, a point with several sensors counted once."""
    xyz = np.asarray(geometry.node_xyz, dtype=float).reshape(-1, 3)
    return ', '.join(repr(float(each)) for each in xyz[sorted({hit[0] for hit in hits})].mean(
        axis=0))


def _asked_geometry(params: Mapping[str, Any]) -> None:
    if not params['geometry']:
        raise bad_request(f'name the geometry that places the sensors of {params["source"]}',
                          of_param('geometry'))


def _mapped_point(project: Any, params: Resolved) -> Resolved:
    """The params with the point the source's motions are of, which its map says."""
    name = params['source']
    held = next((project[now] for each in project.values()
                 if type(each).__name__ == 'DerivationRecord'
                 for step in reversed(each.steps) if step['operation'] == 'project.map_to_component'
                 and any(each.aliases.get(made['name'], made['name']) == name
                         for made in step['produced'])
                 for read in step['reads'] if read.get('param') == 'map'
                 and (now := each.aliases.get(read['name'], read['name'])) in project), None)
    point = getattr(held, 'reference_point', None)
    typed = params['reference_point'].strip()
    if point is None:
        if typed:
            return params
        raise refused(f'{name} is the motions of a point, and the map that made it is not in the '
                      'project to say which: type the reference point',
                      detail=of_param('reference_point'))
    if typed and not np.allclose(parse_numbers(typed, 'the reference point'), point,
                                 rtol=0.0, atol=1e-9):
        raise refused(f'{name} is the motions of the point {", ".join(f"{x:g}" for x in point)} m, '
                      'which its map was made about. Leave the reference point blank, or make a map '
                      'about the other point', detail=of_param('reference_point'))
    said = ', '.join(repr(float(each)) for each in point)
    return params if typed else Resolved({**params, 'reference_point': said},
                                         params.given - {'reference_point'})


def _with_point(project: Any, params: Resolved) -> tuple[Resolved, bool]:
    """The params with the reference point they stand on when none is typed written out, so that
    the step holds it, as nobody's choice; and whether that was done."""
    if of_motions(project[params['source']]):
        return _mapped_point(project, params), False
    if params['reference_point'].strip():
        return params, False
    _asked_geometry(params)
    from hertzforge.drawing.viz.geometry import dof_arrow_vectors

    geometry, first = project[params['geometry']], _in_region(project, params, params['source'])[0]
    dofs = list(dict.fromkeys(first.response_dof))
    hits = [hit for hit in dof_arrow_vectors(geometry, dofs) if hit is not None]
    if not hits:
        return params, False                    # said when the sensors are placed
    return Resolved({**params, 'reference_point': _centroid(geometry, hits)},
                    params.given - {'reference_point'}), True


def _level_set(text: str, motion: str, f: np.ndarray) -> np.ndarray | None:
    """The level of a motion as entered, on these lines; None where it is from the data."""
    text = text.strip()
    if text.lower() in _FROM_DATA:
        return None
    if text.lower() == _ZERO:
        return np.zeros(f.size)
    form = (f'the level of {motion} is "zero", "from the data", one level such as "0.01", or '
            f'breakpoints such as "20: 0.01; 2000: 0.001", not {text!r}')
    pieces = [each.partition(':') for each in text.replace('\n', ';').split(';') if each.strip()]
    try:
        if len(pieces) == 1 and not pieces[0][1]:
            level = np.full(f.size, float(text))
        else:
            at, held = np.array([[float(a), float(b)] for a, colon, b in pieces if colon or 1 / 0]).T
            if (np.diff(at) <= 0).any() or (at <= 0).any() or (held <= 0).any():
                raise ValueError
            level = np.exp(np.interp(np.log(f), np.log(at), np.log(held)))
    except (ValueError, ZeroDivisionError):
        raise ValueError(form) from None
    if not (np.isfinite(level) & (level >= 0)).all():
        raise ValueError(form)
    return level


def _levels_set(params: Mapping[str, Any], f: np.ndarray) -> dict[str, np.ndarray]:
    out = {m: _level_set(str(params.get(f'level_{m.lower()}') or ''), m, f) for m in tc.MOTIONS}
    return {m: level for m, level in out.items() if level is not None}


def rigid_said(table: tc.TableReference) -> dict[str, Any]:
    """The rigid misfit at the gauges, the largest over the records: `rigid`, whether it is within
    the limit, or None where no gauge can be checked against the others; the misfit over the limit,
    `times_limit`, with its line, gauge and record; the `bands` over the limit; the `limit`, a share
    of the gauges' mean autospectrum; and `words`, which say what it does not show."""
    share = 1.0 - table.rigid_share
    if isinstance(table.geometry, tc.MotionPoint):
        return {'rigid': None, 'times_limit': None, 'limit': round(share, 6), 'bands': [], 'words':
                'Not a check here: the source is the motions a map gave, and no gauge is fitted. '
                'What is known of the map is in the findings of Map to Component'}
    out: dict[str, Any] = {'rigid': None, 'times_limit': None, 'limit': round(share, 6),
                           'bands': [], 'words':
                           'Cannot be told: no gauge can be checked against the others, since the '
                           f'{count_of(len(table.geometry.sensors), "sensor", verb="only just give")} the '
                           'motions. '
                           'Add a sensor to check it.'}
    worst = None
    for each in table.quality:
        if not each.checkable.any():
            continue
        relative = np.where(np.isfinite(each.relative) & each.checkable, each.relative, 0.0)
        line, gauge = np.unravel_index(int(np.argmax(relative)), relative.shape)
        if worst is None or relative[line, gauge] > worst[0]:
            worst = (float(relative[line, gauge]), float(each.frequencies[line]),
                     each.gauges[gauge], each)
    if worst is None:
        return out
    size, at, gauge, each = worst
    bands = [] if each.holds(table.rigid_share).all() else [
        (float(low), float(high)) for low, high in each_run(each, table.rigid_share)]
    out |= {'rigid': size <= share, 'times_limit': round(size / share, 4), 'at_hz': at,
            'gauge': gauge, 'record': each.label, 'bands': [list(band) for band in bands]}
    limit = f'the limit, {100.0 * share:g} % of the gauges\' mean autospectrum'
    if out['rigid']:
        out['words'] = (f'Within the limit: at most {size / share:.2g} times {limit}, at '
                        f'{hertz(at)} on {gauge}')
    else:
        over = few_said([hertz(low, high) for low, high in bands], NAMED)
        out['words'] = (
            f'Over the limit: {size / share:.2g} times {limit}, at {hertz(at)} on {gauge}. '
            f'Over it from {over}: a table specification cannot represent these points there, since it '
            'takes them as one rigid part. Specify at the control points, or limit the band')
    out['words'] += '. ' + NOT_WHERE_NO_GAUGE.removesuffix('.')
    return out


def each_run(quality: tc.FitQuality, share: float) -> list[tuple[float, float]]:
    """The bands where the rigid fit does not hold."""
    return rm.flagged_runs(quality.frequencies, ~quality.holds(share))


def _motions(text: str) -> list[str]:
    out = [piece.strip().upper() for piece in text.replace(';', ',').split(',') if piece.strip()]
    for each in out:
        if each not in tc.MOTIONS:
            raise ValueError(f'{each!r} is not a motion; one of ' + ', '.join(tc.MOTIONS))
    return out


def _ceilings(text: str) -> dict[str, float]:
    out = {}
    for piece in text.replace(';', ',').split(','):
        if not piece.strip():
            continue
        motion, colon, value = piece.partition(':')
        try:
            if not colon:
                raise ValueError
            (each,) = _motions(motion)
            if each in out:
                raise ValueError
            out[each] = float(value)
        except ValueError:
            raise ValueError(f'a ceiling is a motion and a level such as "RX: 0.01", one for each motion, not '
                             f'{piece.strip()!r}') from None
    return out


def _lines_kept(params: Mapping[str, Any], records: Sequence[rm.RecordMatrix]) -> np.ndarray:
    """The lines a reference from these records is on."""
    f, band = records[0].frequencies, _band(params, records)
    return f[(f > 0) & (True if band is None else (f >= band[0]) & (f <= band[1]))]


def build_table(project: Any, params: Mapping[str, Any]
                ) -> tuple[tc.TableReference, list[rm.RecordMatrix], list[str]]:
    """The reference `project.derive_table_reference` makes, with the records read."""
    given = of_motions(project[_sources(project, params)[0]])
    records, notes = _records(project, {
        **params, 'quantity': MOTIONS_OF_A_POINT if given else 'acceleration'})
    names = [r.label for r in records]
    asked = {m: params[f'state_{m.lower()}'] for m in tc.MOTIONS if params[f'state_{m.lower()}']}
    if given:
        geometry: tc.RigidGeometry = tc.MotionPoint.of(
            records[0].channels, parse_numbers(params['reference_point'], 'the reference point'),
            UNITS['acceleration'], 'm')
        absent = [m for m in tc.MOTIONS if m not in records[0].channels]
        wrong = [m for m in absent if asked.get(m, 'free') != 'free']
        if wrong:
            raise ValueError(f'{names[0]} does not hold {", ".join(wrong)}: leave '
                             f'{"it" if len(wrong) == 1 else "them"} free, or make a map that gives '
                             f'{"it" if len(wrong) == 1 else "them"}')
        asked |= dict.fromkeys(absent, 'free')
        notes = [*notes, 'the motions are the ones the source holds, and no sensor is fitted: a '
                 'control accelerometer of the test needs a response transformation of its own'
                 + (f'. {", ".join(absent)} are not in it, and are free' if absent else '')]
    else:
        _asked_geometry({**params, 'source': names[0]})
        geometry = _geometry(project, params['geometry'], records[0].channels,
                             params['reference_point'])
    states = tc.motion_states(params['states'], **asked)
    poor = _motions(params['accept_motions'])
    # each is asked for before the first that is not accepted is refused, so one look settles all
    waits = [motion_acceptance(motion, names) for motion in poor]
    for finding in [each for each in waits if not _is_accepted(project, params, each)] or waits:
        _accepted(project, params, finding)
    rule = (_annex_rule(project, params, names) if params['method'] == 'annex'
            else _limit_rule(params))
    table = tc.derive_table_reference(
        records, geometry, states, rigid_share=params['rigid_share'], method=_method_of(params),
        rotations=params['rotations'], ceilings=_ceilings(params['ceilings']),
        levels=_levels_set(params, _lines_kept(params, records)), band=_band(params, records), condition_limit=params['condition_limit'],
        accept_poorly_resolved=poor, **rule, **_cross_rules(params))
    return table, records, notes


def _of_what(table: tc.TableReference) -> str:
    """What the motions of a reference are of, in words."""
    if isinstance(table.geometry, tc.MotionPoint):
        return 'a component\'s interface, as its map gave them'
    return count_of(len(table.geometry.sensors), 'sensor')


def _level_from(table: tc.TableReference, motion: str) -> str:
    """Where the level of a motion is from, in words."""
    if table.states[motion] != 'specified':
        return ''
    ref = table.reference
    if motion not in ref.settings.get('levels_entered', []):
        return 'From the data'
    return 'As entered' if ref.autospectra[:, ref.channels.index(motion)].any() else 'Zero, not controlled'


def _overall_of(table: tc.TableReference, motion: str) -> str:
    """The rms of a motion specified in its own unit, and that of a rotation in g per meter in
    rad/s² too, which is how a specification's overall level gives it."""
    ref = table.reference
    if motion not in ref.channels:
        return ''
    level = rms(ref.frequencies, ref.autospectra[:, ref.channels.index(motion)])
    unit = table.units[motion]
    said = f'{digits(level)} {pretty_unit(unit)} rms'
    if level == 0.0 or not motion.startswith('R') or 'rad' in unit:
        return said
    return f'{said}, which is {digits(level * si_factor(unit))} rad/s² rms'


def _of_table(table: tc.TableReference, record: str, entered: str) -> list[SpecifyFinding]:
    """What the fit, the layout and the way the reference is carried leave to settle; `entered` is
    `_of_reference`'s."""
    out = _of_reference(table.reference, record, entered=entered)
    for each in table.findings:
        more: dict[str, Any] = {}
        if each['kind'] == 'motions_poorly_resolved' and 'condition' in each['size']:
            # one specified was accepted by name before this ran, and one free is not specified:
            # only a limited one, whose ceiling rests on it, is still open
            open_yet = [m for m in each['where']['motions'] if table.states[m] == 'limited']
            more['person_only'] = bool(open_yet)
        out.append(_of_core(each, record, **more))
    for motion in table.ceilings:
        out.append(_finding('limit_in_side_file', record, channel_name=motion, effect=SIDE_FILE))
    out.append(_finding('transformation_reader', record, effect=ONE_READER))
    return out


#: a misfit under this many times its limit is the rounding of a rigid-body map's own arithmetic
_BY_CONSTRUCTION = 1e-4


def _no_check_of_a_rigid_map(project: Any, names: Sequence[str], rigid: Mapping[str, Any]
                             ) -> dict[str, Any]:
    """`rigid_said`, for sources a rigid-body map reached: such a map gives the motion of a rigid
    body, so no misfit there says anything of the structure. Where nothing else was fitted it is no
    check, and where something was, the words say which band they are silent on."""
    said = [each.partition(f'{REACHED}{REACHED_WORDS["rigid"]} ')[2] for name in names
            for each in routes_said(how_mapped(project[name]))
            if each.startswith(f'{REACHED}{REACHED_WORDS["rigid"]}')]
    if not said or rigid['times_limit'] is None:
        return dict(rigid)
    where = f'a rigid-body map made the motion of {" and ".join(dict.fromkeys(said))}'
    if rigid['times_limit'] >= _BY_CONSTRUCTION:
        return {**rigid, 'words': f'{rigid["words"]}. It says nothing of the lines where {where}'}
    return {**rigid, 'rigid': None, 'words':
            f'Not a check here: {where}, so the points fit a rigid body whatever the structure '
            'does. ' + NOT_WHERE_NO_GAUGE.removesuffix('.')}


def derive_table_reference(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.derive_table_reference`: the motions of a reference point of a rigid part, from
    the sensors on it, as a reference (`core.table_coordinates.derive_table_reference`)."""
    params, joined = _with_events(project, _said_region(_as_first_given(
        project, params, 'project.derive_table_reference')))
    names = _sources(project, params)
    annex, method = params['method'] == 'annex', _method_of(params)
    params, middle = _with_point(project, Resolved({**params, 'source': names[0]}, params.given))
    params, exposed = _with_exposures(project, params, names)
    params, told, left = _with_terms(project, params, names, annex)
    params, from_stated = stated_band.filled_in(project, params, names)
    told += from_stated
    with step_of(project, 'project.derive_table_reference', params, 'shape',
                 {'source': names[:1], 'more': names[1:],
                  **({'geometry': [params['geometry']]} if params['geometry'] else {}),
                  **_region_read(params)}) as step:
        with core_refusals():
            table, records, notes = build_table(project, params)
            spec = _marked(project, table.reference.to_specification(), names)
        ref = table.reference
        counted, shared = _counted(project, params, records)
        notes = [*notes, *ref.notes, *joined, *exposed, *told, *counted,
                 *_weighing(project, params, names, records)]
        findings = [*band_ends.shared(project, names)[1],
                    *_of_mapped(project, names, records, params['averages']),
                    *coherence(project, names, ref.channels, *_ends(ref)),
                    *_of_table(table, ', '.join(names), _entered_by(params)), *shared, *left,
                    *_stated_for_many(method, params, records),
                    *stated_band.under_it(project, params['derivation'], names[0],
                                          _lines_kept(params, records), len(records)),
                    *under_the_range(spec, ', '.join(names))]
        added = _added(project, of_several(project, names, 'Table Reference' + {
            'annex': '', 'damage_weighted': ' (Damage-Weighted)',
            'limit_rebuild': ' (Proposed)'}[method], params['derivation']), spec, names[0])
        step.produced.append(added)
        step.note = (f'{ref.standing}; motions about {_point_said(params["reference_point"])} of '
                     f'{_of_what(table)}; the response transformation is '
                     'written with the reference folder')
        events = _events_counted(project, params, records, method, ref.frequencies)
        excess = _sum_excess(ref, events)
        playable = realizable_said(ref)
        rigid = _no_check_of_a_rigid_map(project, names, rigid_said(table))
        margin = margin_delivered(ref, params['margin_db'] if annex else None)
        entered = ref.settings.get('levels_entered', [])
        _quality(step, findings, notes, names[0], records, _adders(params, len(names)),
                 realizable=playable, rigid=rigid, levels_from={
                     m: ('zero' if m in entered and not ref.autospectra[:, k].any() else
                         'entered' if m in entered else 'data')
                     for k, m in enumerate(ref.channels)}, **margin, **({'events_counted': events} if events else {}),
                 cross_terms=ref.cross_terms, condition=float(table.fit.scaled_condition), resolved=list(table.fit.resolved),
                 limited=list(table.ceilings),
                 ceilings={motion: {'rms': rms(ref.frequencies, level) * si_factor(table.units[motion])}
                           for motion, level in table.ceilings.items()}, **_shortfalls(ref), **_apart(ref), **_alike(ref), **excess,
                 **_agreement(ref))
        _presets(step, *_preset_of(params, method),
                 _own(params, 'rigid_share', 'condition_limit'))
    rows = [v.row(RIGID_MISFIT, rigid['words'], None,
                  {True: 'pass', False: 'fail', None: 'warn'}[rigid['rigid']]),
            _realizable_row(playable), *_made_row(project, added, names),
            *_rests_on(project, names), _events_row(events, len(records)), *_margin_row(margin),
            v.row('Reference point', _point_said(params['reference_point']) + (
                ', the centroid of the control points' if middle else ''), None, 'info'),
            v.row('Method', ref.standing, None, 'info' if ref.method == 'annex' else 'warn'),
            *_excess_rows(excess), v.row('Fit', table.fit.describe(), None, 'info')]
    quality = []
    for each in table.quality:
        lines = [v.drawable(gauge, 'measured', each.frequencies, 100.0 * each.explained[:, k],
                            x_above_zero=True) for k, gauge in enumerate(each.gauges)]
        quality.append(v.spectrum(f'{each.label}: motion the rigid fit explains', FREQUENCY,
                                  v.axis('Explained', '%', 'linear'), lines, link='frequency'))
    limits = [v.spectrum(
        f'{motion}: ceiling, carried in a side file', FREQUENCY,
        v.axis('Ceiling', density_label(pretty_unit(table.units[motion])), 'log'),
        [v.drawable(motion, 'tolerance', ref.frequencies, level, positive=True,
                    x_above_zero=True)], link='frequency')
        for motion, level in table.ceilings.items()]
    states = v.table('Motions', ('Motion', 'State', 'Level', 'Overall', 'Unit',
                                 'Rests on Unchecked'), [
        [m, table.states[m].capitalize(), _level_from(table, m), _overall_of(table, m),
         pretty_unit(table.units[m]),
         ', '.join(table.unchecked_motions.get(m, ()))] for m in tc.MOTIONS])
    return [v.reading(added, rows), *matrix_views(added, ref), *limits, *quality, states,
            *_shortfall_view(ref), *_apart_view(ref), *_agreement_view(ref),
            *_said(findings, notes)]


# ---- the folder a controller reads ----------------------------------------------------------

DERIVED_IN = Param('derivation', 'Derivation', 'enum', options_from='objects:derivation_record')
SPECIFICATION = Param('specification', 'Reference', 'enum', options_from='objects:specification')
FOLDER = Param('folder', 'New folder on the service\'s machine', 'string', path=True)

#: how each operation's reference is made again from its step, for its folder
BUILDERS = {'project.derive_reference_matrix': build_annex,
            'project.derive_limit_rebuild': build_limit,
            'project.reference_from_levels': build_levels,
            'project.derive_table_reference': build_table}


def _made_by_another(project: Any, name: str) -> str:
    """Which derivation did make a reference, and so where its folder is written from; else that
    none did and which steps would."""
    for other, record in project.items():
        if isinstance(record, DerivationRecord):
            was = {now: then for then, now in record.aliases.items()}.get(name, name)
            if any(step['operation'] in BUILDERS and any(
                    each['name'] == was for each in step['produced']) for step in record.steps):
                return f'. {other} made it: open that derivation, and write it from there'
    return ('. The folder is written of what Derive Reference Matrix, Rebuild Matrix at a Limit, '
            'Reference from Levels or Table Coordinates made')


def write_reference_folder(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.write_reference_folder`: a reference a step of the derivation made, as the folder
    the random module for several shakers reads, with the response transformation and the
    ceilings a specification has no place for. It is made again from the step's own values, and
    refused unless its sources and the specification are still what the step recorded."""
    record, name = project[params['derivation']], params['specification']
    called = {now: then for then, now in record.aliases.items()}
    was = called.get(name, name)
    step = next((each for each in reversed(record.steps) if each['operation'] in BUILDERS
                 and any(made['name'] == was for made in each['produced'])), None)
    if step is None:
        raise refused(f'no step of {params["derivation"]} made {name} as a reference matrix'
                      + _made_by_another(project, name))
    made = next(each for each in step['produced'] if each['name'] == was)
    if content_hash(project[name]) != made['sha256']:
        raise refused(f'{name} is not what its step made; do the step again')
    for each in step['reads']:
        now = record.aliases.get(each['name'], each['name'])
        if now != each['name']:
            raise refused(f'{each["name"]}, which it was made from, is now called {now}; name it '
                          'as it was to write the folder')
        if now not in project or content_hash(project[now]) != each['sha256']:
            raise refused(f'{now} is not what {name} was made from; do the step again')
    stale = stale_product(project, record, was)
    if stale:
        raise refused('; '.join(stale) + '. Do the step again, or a person accepts it by that name')
    folder = os.path.expanduser(params['folder'].strip())
    if not os.path.isabs(folder):
        raise refused(f'{params["folder"]!r} is not a full path; name a folder to write',
                      detail=of_param('folder'))
    if os.path.isdir(folder) and os.listdir(folder):
        raise refused(f'{folder} is not empty; name a new folder', detail=of_param('folder'))
    with core_refusals():
        built, _read, _notes = BUILDERS[step['operation']](
            project, {**step['params'], 'derivation': params['derivation']})
        ref = built.reference if isinstance(built, tc.TableReference) else built
        steps = np.diff(ref.frequencies)
        if not np.allclose(steps, steps[0], rtol=1e-6):
            raise ValueError('its lines are not evenly spaced, as a controller\'s are')
        df = float(steps[0])
        # the folder's layout has no field for a model's prediction, so its provenance says it
        predicted = [str(each) for each in project[name].comment
                     if str(each).startswith(PREDICTED)]
        digest = built.write(folder, df_hz=df, lines=round(float(ref.frequencies[-1]) / df) + 1,
                             assumptions=predicted)
    rows = [v.row('Folder', folder, None, 'info'), v.row('Content', digest, None, 'info'),
            v.row('Line spacing', df, 'Hz', 'info'),
            v.row('State', f'Revision {record.revision}, issued' if record.frozen
                  else 'A draft: the derivation is not issued', None,
                  'info' if record.frozen else 'warn')]
    if rests_on_simulated(project, name):
        rows.append(v.row('Data', SIMULATED, None, 'warn'))
    rows += _rests_on(project, [name])
    if isinstance(built, tc.TableReference):
        rows += [v.row('Not controlled', f'{", ".join(built.at_zero)}, entered as zero. '
                       f'{tc.NOT_CONTROLLED}', None, 'warn')] if built.at_zero else []
        rows += v.notes([ONE_READER, *([SIDE_FILE] if built.ceilings else [])], 'warn')
    return [v.reading(f'{name} written', rows)]


# ---- 3. field gauges to lab control points --------------------------------------------------

FIELD = Param('source', 'Field matrix, at the gauges', 'enum',
              options_from='objects:psd|specification')
#: what is read of every source named; left out of a step where it is blank (`_said_region`)
REGION = Param('region', 'Region to read (blank: every channel)', 'enum', default='',
               options_from='objects:region')
MAPPED_WITH = replace(MORE, label='And these, mapped alike (one to a line)', multiline=True)
SHAPES = Param('shapes', 'Mode shapes', 'enum', options_from='objects:shape_set')
CONTROLS = Param('controls', 'Control points (nodes "12, 45", or DOFs "12X+, 45Z+")', 'string',
                 suggest='project.suggest_controls')
COUNT = Param('count', 'Points for Suggest to choose', 'integer', default=4, min=1, max=100,
              step=1)
CANDIDATES = Param('candidates', 'Nodes Suggest may choose from ("1-200, 340"; blank: every node '
                   'with shapes in three directions)', 'string', default='')
BANDS = Param('bands', 'Bands (Hz: "100-230, 230-400")', 'string')
RULE = Param('rule', 'Modes of a band', 'enum', options=(
    Option('nearest', 'The nearest, so many'),
    Option('factor', 'Those within a factor of the band')))
NEAREST = Param('nearest', 'Modes, nearest first', 'integer', default=0, min=0, max=1000, step=1,
                shown_with=('rule', 'nearest'),
                required_when='the modes of a band are the nearest to it')
FACTOR = Param('factor', 'Factor', 'number', default=0.0, min=0.0, max=100.0, step=0.1,
               shown_with=('rule', 'factor'),
               required_when='the modes of a band are those within a factor of it')
ALLOWED = Param('allowed_db', 'Error the model may have', 'number', unit='dB', min=0.0, max=30.0,
                step=0.5)
GAUGE_ERROR = Param('gauge_error_percent', 'Error of a gauge (this project\'s own default)',
                    'number', default=100.0 * ftl.GAUGE_ERROR, unit='%', min=0.1, max=100.0, step=0.5)
REGULARIZE = Param('regularize', 'Tikhonov weight for unresolved bands (0: refuse them)',
                   'number', default=0.0, min=0.0)
LEAVE_OUT = Param('leave_out', 'Left out at a time', 'enum', default='point', options=(
    Option('point', 'Each whole point'), Option('channel', 'One channel (optimistic)')))
IN_PART = Param('accept_bands', 'Bands checked in part to use, as accepted ("230-400")',
                'string', default='', reads='bands are in Hz')
ZONE = Param('zone', 'Zone level, above the model\'s limit', 'enum', default='',
             options_from='objects:psd|specification')
ZONE_RECORD = Param('zone_record', 'Zone level record', 'integer', default=1, min=1, step=1)


def _rule(params: Mapping[str, Any]) -> ftl.ModeRule:
    if params['rule'] == 'nearest':
        if not params['nearest']:
            raise Needs('say how many modes are the nearest; there is no default', 'nearest')
        return ftl.ModeRule(nearest=params['nearest'])
    if not params['factor']:
        raise Needs('say the factor modes are taken within; there is no default', 'factor')
    return ftl.ModeRule(factor=params['factor'])


def _modes(shapes: Any) -> np.ndarray:
    """The modes' frequencies, a solver's near-zero rigid-body ones at 0 Hz."""
    f = np.asarray(shapes.frequency, dtype=float)
    return np.where(f < RIGID_BELOW, 0.0, f)


def _phi(shapes: Any, name: str, dofs: Sequence[str]) -> np.ndarray:
    from hertzforge.core.transform import matrix_at

    at = matrix_at(shapes, dofs)
    if at.missing:
        raise ValueError(f'{name} has no shape at {", ".join(at.missing)}')
    values = np.asarray(at.values)
    if np.iscomplexobj(values) and np.abs(values.imag).max() > 0:
        raise ValueError(f'{name} holds complex shapes, and the mapping takes real ones')
    return np.real(values)


def _dofs(text: str) -> list[str]:
    """Control DOFs from nodes, each in three directions, or DOFs."""
    out: list[str] = []
    for piece in text.replace(';', ',').replace('\n', ',').split(','):
        piece = piece.strip()
        if piece:
            out += [f'{int(piece)}{axis}+' for axis in 'XYZ'] if piece.isdigit() else [piece]
    if not out:
        raise Needs('name the control points: nodes, or DOFs', 'controls')
    if len(set(out)) != len(out):
        raise ValueError('a control point is named twice')
    return out


def _is_rotation(dof: str) -> bool:
    return parse_dof(dof)[1].upper().startswith('R')


def _field(project: Any, name: str, data: Any = None
           ) -> tuple[np.ndarray, list[str], np.ndarray, list[str]]:
    """(lines, gauges, matrix, notes) of a field matrix, without 0 Hz: of the object `name`, or of
    `data`, what of it is read."""
    dofs, matrix, notes = _square(project[name] if data is None else data, name, 'acceleration')
    f = np.asarray(project[name].abscissa, dtype=float)
    return f[f > 0], dofs, matrix[f > 0], notes


def _averages_of(data: Any, quantity: str) -> float | None:
    """The independent averages a matrix's records of one quantity are worth, the least of them,
    as `_records` reads them; None for one that does not say."""
    worth = getattr(data, 'statistical_dof', None)
    if worth is None:
        return None
    held = np.asarray(worth, dtype=float)[[data.known_dim(k) == f'{quantity}**2/frequency'
                                           for k in range(data.num_records)]]
    return float(held.min()) / 2.0 if held.size and np.isfinite(held).all() else None


def _conditions(out: ftl.Expansion) -> dict[str, Any]:
    """The condition number of each band's fit, as a step's quality holds it."""
    return {f'{hertz(fit.low, fit.high)}': float(f'{fit.condition:.4g}')
            if np.isfinite(fit.condition) else 'not told apart' for fit in out.bands}


def _gains(out: ftl.Expansion) -> dict[str, Any]:
    """What an error at the gauges grows by, by band, as a step's quality holds it."""
    most = ftl.gain_allowed(out.check.allowed_db, out.gauge_error)
    held: dict[str, Any] = {}
    for fit in out.bands:
        gains = out.judged_gains(fit)
        held[hertz(fit.low, fit.high)] = (
            'refused' if fit.target_gain is None else 'not judged' if not gains else {
                'at_the_worst_target': float(f'{max(gains.values()):.4g}'),
                'worst_target': max(gains, key=lambda each: gains[each]),
                'overall': float(f'{fit.gain:.4g}'), 'limit': round(most, 3),
                'gauge_error_percent': 100.0 * out.gauge_error})
    return held


def _status_rows(check: ftl.LeaveOneOut) -> list[list[str]]:
    """The check, a row per band."""
    rows = []
    for k, (low, high) in enumerate(check.bands):
        errors = check.band_db[k]
        read = np.isfinite(errors)
        worst = (f'{errors[read].max():.2f} dB at '
                 f'{check.gauges[int(np.nanargmax(np.where(read, errors, np.nan)))]}'
                 if read.any() else 'not judged')
        used = ('Yes' if high <= check.limit else
                'Accepted, but past the limit' if (low, high) in check.accepted else 'No')
        rows.append([hertz(low, high),
                     check.status[k].replace('_', ' ').capitalize(),
                     worst, ', '.join(check.unchecked[k]), used])
    return rows


def _check_said(check: ftl.LeaveOneOut, limit: float) -> str:
    """The check in a line, as what rests on the mapping carries it: how far up the model was
    used, and each band's status and worst gauge."""
    return f'used to {hertz(limit)}; ' + ', '.join(
        f'{band} {status.lower()}, {worst}' + (', accepted' if edges in check.accepted else '')
        for edges, (band, status, worst, *_rest)
        in zip(check.bands, _status_rows(check), strict=True))


def _is_reference(data: Any) -> bool:
    """Whether a field matrix given is a specification, so derived and not measured."""
    from hertzforge.core.data import Specification

    return isinstance(data, Specification)


def _of_check(out: ftl.Expansion, record: str) -> list[SpecifyFinding]:
    check, found = out.check, []
    kinds = {ftl.FAIL: 'model_band_failed', ftl.IN_PART: 'model_band_in_part',
             ftl.UNCHECKED: 'model_band_unchecked'}
    # where the model stops is the lowest band here that nobody accepted: no finding of its own
    for k, (low, high) in enumerate(check.bands):
        if check.status[k] not in kinds:
            continue
        errors = check.band_db[k][np.isfinite(check.band_db[k])]
        accepted = (low, high) in check.accepted
        gauge, _error, over = check.worst[k] or ('', 0.0, 0.0)
        many = int((errors > check.allowed_db).sum())
        said = {'model_band_failed': f'{many} of {count_of(check.band_db.shape[1], "gauge")} left '
                                     f'out '
                                     f'{agreeing(many, "were")} not predicted within what was '
                                     f'allowed, the worst: {gauge} is '
                                     f'{over:.2f} dB over',
                'model_band_in_part': 'Some gauges could not be checked: '
                                      + ', '.join(check.unchecked[k]),
                'model_band_unchecked': 'No gauge could be checked'}[kinds[check.status[k]]]
        given: dict[str, Any] = {}
        if accepted:
            given = {'default_action': 'accept_by_name', 'actions': ('stop_model', 'add_gauges')}
        found.append(_finding(
            kinds[check.status[k]], record, bands=((low, high),),
            measured=float(errors.max()) if len(errors) else None, unit='dB',
            limit=check.allowed_db if len(errors) else None,
            measure='at the worst gauge' if len(errors) else '',
            facts={'accepted': accepted, 'gauge': gauge, 'over_allowed': many,
                   'not_checked': list(check.unchecked[k])},
            effect=said + ('; accepted by name.' if accepted else '; the model is not used '
                           'there or above.'), **given))
    for fit in out.poorly_conditioned:
        gains = out.judged_gains(fit)
        target = max(gains, key=lambda each: gains[each]) if gains else ''
        gain = gains.get(target, float('nan'))
        effect = (f'An error at the gauges is {gain:.3g} times as large at {target}. With '
                  f'{100 * out.gauge_error:g} percent of error at a gauge that is over the '
                  f'{check.allowed_db:g} dB allowed. The leave-one-out check cannot see it.')
        if fit.weight is not None:
            effect = ('The gauges cannot tell the modes apart and the fit is regularized. What it '
                      'holds back is an error neither the gain nor the leave-one-out check shows.')
        found.append(_finding(
            'fit_poorly_conditioned', record, channel_name=target, bands=((fit.low, fit.high),),
            facts={'regularized': fit.weight is not None, 'gauge_error': out.gauge_error,
                   'allowed_db': check.allowed_db},
            effect=effect, **({
                'measured': float(gain), 'measure': 'times the gauges\' error',
                'limit': ftl.gain_allowed(check.allowed_db, out.gauge_error)} if gains else {})))
    if out.not_judged:
        found.append(_finding(
            'gain_not_judged', record, channel_name=', '.join(out.not_judged),
            effect='How much an error at the gauges grows by there is not judged by this look: it '
                   'compares motions of one kind, and a rotation among translations has a gain '
                   'that changes with the model\'s unit of length. An error there can be large '
                   'and nothing here would show it.'))
    return found


def _object_like(like: Any, f: np.ndarray, matrix: np.ndarray, dofs: Sequence[str],
                 said: str, source: str | None) -> Any:
    """A matrix at `dofs` as an object of the kind of `like`, a specification or a set of PSDs."""
    from hertzforge.core.data import Psd, Specification

    n = len(dofs)
    of = ['angular_acceleration' if _is_rotation(dof) else 'acceleration' for dof in dofs]
    kind = Specification if isinstance(like, Specification) else Psd
    out = kind(f, np.array([matrix[:, i, j] for i in range(n) for j in range(n)]),
               response_dof=[a for a in dofs for _b in dofs],
               reference_dof=[b for _a in dofs for b in dofs],
               ordinate_dim=[f'{a}**2/frequency' if a == b else f'{a}*{b}/frequency'
                             for a in of for b in of], comment=[said] * n * n)
    out.interpolation = 'bin'
    out.source = source
    return out


class _Mapped(NamedTuple):
    """One field matrix taken to the control points: the object `made`, the expansion, what is
    left of it at the lines kept, and what is to be said."""

    name: str
    made: Any
    out: ftl.Expansion
    limit: float
    shown: rm.ReferenceMatrix
    findings: list[SpecifyFinding]
    notes: list[str]


def _rigid_missing(shapes: Any, name: str, then: str = 'map again') -> str:
    """How to add the rigid-body modes to a shape set that has none, as one fitted to a test has
    none, and what to do `then`; '' for a set that has them."""
    if (np.asarray(shapes.frequency, dtype=float) < RIGID_BELOW).any():
        return ''
    scaled = f', mass-normalized because {name} has units' if shapes.units_defined else ''
    return (f'. {name} has no rigid-body modes (none under {RIGID_BELOW:g} Hz), and a structure '
            'that was free or softly held in the field moves as a rigid body as well. To add '
            f'them: Generate Rigid Body Modes from its geometry{scaled}, Project onto Basis DOFs '
            f'to put them at the DOFs of {name}, Merge into One with {name}, and {then}')


def _map_one(project: Any, params: Mapping[str, Any], name: str, targets: Sequence[str]
             ) -> _Mapped:
    """One field matrix through the mode shapes (`core.field_to_lab.expand`), with the zone's
    level above where the model is supported, or nothing there."""
    from hertzforge.core.compliance import log_interpolate

    shapes_name, zone = params['shapes'], params['zone']
    read_of, narrowed = _in_region(project, params, name)
    f, gauges, matrix, notes = _field(project, name, read_of)
    notes = [*narrowed, *notes]
    f, matrix = _filled(f, matrix, band_ends.ends_of(project, name).band)
    shapes = project[shapes_name]
    turning = [dof for dof in targets if _is_rotation(dof)]
    if zone and turning:
        raise Needs(f'the zone level is an acceleration, and {", ".join(turning)} '
                    f'{"is a rotation" if len(turning) == 1 else "are rotations"}: '
                    'leave the zone level blank, or name translations only',
                    'zone', 'controls')
    bands = _bands(params['bands'], 'the bands')
    in_part = _bands(params['accept_bands'], 'the bands accepted')
    for band in in_part:
        if band not in bands:
            raise ValueError(f'{hertz(band[0], band[1])} is not one of the bands')
        _accepted(project, params, band_acceptance(*band, name))
    out = ftl.expand(
        f, matrix, _phi(shapes, shapes_name, gauges),
        _phi(shapes, shapes_name, targets), _modes(shapes), bands, _rule(params),
        allowed_db=params['allowed_db'], regularize=params['regularize'] or None,
        gauges=gauges, targets=targets, leave_out=params['leave_out'],
        accept_in_part=in_part,
        gauge_error=params['gauge_error_percent'] / 100.0,
        same_kind=[{_is_rotation(dof)} == {_is_rotation(g) for g in gauges}
                   for dof in targets])
    level = np.full(len(f), np.nan)
    if zone:
        held, record = band_ends.filled(project, zone)[0], params['zone_record'] - 1
        if record >= held.num_records:
            raise ValueError(f'{zone} has {count_of(held.num_records, "record")}')
        if held.known_dim(record) != 'acceleration**2/frequency':
            raise ValueError(f'{held.record_label(record)} of {zone} is not a level of '
                             'acceleration')
        level = log_interpolate(f, held.abscissa, np.real(held.ordinate[record])) \
            / si_factor(UNITS['acceleration']) ** 2
    spliced = ftl.splice_zone_level(out, level)
    keep = spliced.source != ftl.NOTHING
    if keep.sum() < 2 or not (spliced.source == ftl.MODEL).any():
        status = '; '.join(f'{row[0]}: {row[1].lower()}, {row[2]}'
                           for row in _status_rows(out.check))
        raise ValueError(f'the model is not supported in any band ({status}): '
                         f'{out.check.reason}. ' + (
                             f'{name} is a reference already derived. {WHY_FIRST}. '
                             f'Instead, {MAP_FIRST}' if _is_reference(project[name]) else
                             'Add gauges, change the bands or the modes, or accept by '
                             'name a band checked in part'
                             + _rigid_missing(shapes, shapes_name)))
    read = [name, shapes_name, *([zone] if zone else [])]
    made = _marked(project, _object_like(
        project[name], f[keep],
        spliced.density[keep] * si_factor(UNITS['acceleration']) ** 2, targets,
        f'{name} at the control points through {shapes_name}, to {hertz(spliced.limit)}',
        _label(project, read)), read, predicted=True, check=_check_said(out.check, spliced.limit))
    averages = _averages_of(read_of, 'acceleration')
    if averages is None:
        notes.append(f'{name} does not say how many averages it is worth, so the mapped '
                     'matrix does not either')
    else:
        made.statistical_dof = np.full(made.num_records, 2.0 * averages)
        notes.append(f'{averages:.4g} averages, inherited from {name}: they stand for the '
                     'field\'s scatter and not for the model\'s error'
                     + (', nor for the zone\'s level' if zone else ''))
    findings = _of_check(out, name)
    if _is_reference(project[name]):
        findings.insert(0, _before_mapping(
            project, name,
            effect=f'{WHY_FIRST}. The order that works: {MAP_FIRST}.'))
    shown = rm.ReferenceMatrix(f[keep], spliced.density[keep], tuple(targets),
                               tuple('g/m' if _is_rotation(dof) else UNITS['acceleration']
                                     for dof in targets), 'levels', 'expanded', {})
    return _Mapped(name, made, out, float(spliced.limit), shown, findings,
                   [*notes, *out.notes, *spliced.notes])


def _verdict(each: _Mapped) -> dict:
    """What the check says of one matrix, in a row: how far up the mapping is used, and the
    largest error at a gauge left out over the bands used."""
    check = each.out.check
    used = [k for k, (_low, high) in enumerate(check.bands)
            if high <= check.limit or check.bands[k] in check.accepted]
    errors = check.band_db[used] if used else np.array([[np.nan]])
    words = f'Used to {hertz(each.limit)}, a prediction from the model'
    if np.isfinite(errors).any():
        words += (f'. Gauges left out in turn were predicted within {np.nanmax(errors):.2g} dB '
                  f'there, of the {check.allowed_db:g} dB allowed')
    stopped = len(used) < len(check.bands)
    return v.row(each.name, words + (f'. It stops there: {check.reason}' if stopped else ''),
                 None, 'warn' if stopped else 'pass')


def expand_field(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.expand_field`: field matrices taken from the gauges to the lab's control points
    through mode shapes (`_map_one`), used up to where its leave-one-out check supports it, and
    above that the zone's level with no coherence (`splice_zone_level`) or nothing. Every matrix
    named is mapped alike, in one step, or none is."""
    params = _said_region(params)
    names, zone = _named_once([params['source'], *_lines(params.get('more') or '')]), params['zone']
    shapes_name = params['shapes']
    for name in names:
        if name not in project:
            raise refused(f'the project has no object {name!r} to map')
    with step_of(project, 'project.expand_field', params, 'reduce',
                 {'source': names[:1], 'more': names[1:], 'shapes': [shapes_name],
                  'zone': [zone] if zone else [], **_region_read(params)}) as step:
        with core_refusals():
            targets = _dofs(params['controls'])
            _room(project, names, 'Mapping', (7.0, 2.7), len(targets), params.get('region') or '')
            mapped = []
            for name in names:
                try:
                    mapped.append(_map_one(project, params, name, targets))
                except ValueError as error:
                    if len(names) == 1:
                        raise
                    raise ValueError(f'{name}: {error}. No matrix was mapped') from None
        shared = band_ends.shared(project, [*names, *([zone] if zone else [])])[1]
        added = []
        for k, each in enumerate(mapped):
            added.append(_added(project, after(each.name, 'at Control Points'), each.made,
                                each.name))
            step.produced.append(added[-1])
            step.of[added[-1]] = [each.name, shapes_name, *([zone] if zone else []),
                                  *_region_read(params).get('region', ())]
            _quality(step, [*(shared if not k else []), *each.findings],
                     list(dict.fromkeys(each.notes)), each.name, limit=each.limit,
                     left_out_check=_check_said(each.out.check, each.limit),
                     condition_of_the_fit=_conditions(each.out),
                     gain_to_the_targets=_gains(each.out),
                     **({'channels': list(each.out.check.gauges)} if params.get('region') else {}))
        if len(names) == 1:
            step.of.clear()                     # all that was read
        step.models.append(shapes_name)
        lowest = min(each.limit for each in mapped)
        step.note = (f'a model\'s prediction, not a measurement: {mapped[0].out.rule.describe()}; '
                     f'used to {hertz(lowest)}' + (
                         ' at the least' if len({each.limit for each in mapped}) > 1 else ''))
        _presets(step, _own(params, 'leave_out', 'regularize', 'gauge_error_percent'))
    title = added[0] if len(added) == 1 else f'{len(added)} matrices at the control points'
    checks = [v.table('Leave-one-out check' + ('' if len(mapped) == 1 else f', {each.name}'),
                      ('Band', 'Status', 'Worst Gauge', 'Not Checked', 'Model Used',
                       'Largest Gain to a Target', 'Condition of the Fit (Depends on Mode Scaling)'),
                      [[*row, gain if isinstance(gain, str) else
                        f'{gain["at_the_worst_target"]:.3g}',
                        f'{held:.3g}' if isinstance(held, float) else held] for row, gain, held in
                       zip(_status_rows(each.out.check), _gains(each.out).values(),
                           _conditions(each.out).values(), strict=True)]) for each in mapped]
    read = [*names, shapes_name, *([zone] if zone else [])]
    rows = [*(_verdict(each) for each in mapped),
            *(row for each in added for row in _made_row(project, each, read)),
            v.row('Rests on', f'a model\'s prediction ({shapes_name}), not a measurement', None,
                  'warn'),
            *(v.row('Model used to' + ('' if len(mapped) == 1 else f', {each.name}'), each.limit,
                    'Hz', 'info') for each in mapped),
            *(v.row('Why it stops' + ('' if len(mapped) == 1 else f', {each.name}'),
                    each.out.check.reason, None, 'info') for each in mapped),
            *(v.row('The check', each, None, 'info')
              for each in (MEASURED_ON, *CHECK_LIMITS, _GAIN_IS, _CONDITION_IS))]
    plots = matrix_views(f'{added[0]}, a model\'s prediction', mapped[0].shown)
    for name, each in list(zip(added, mapped, strict=True))[1:]:
        plots += matrix_views(f'{name}, a model\'s prediction', each.shown)[:1]
    places = _places_view(project, [('Gauge', _nodes_of(mapped[0].out.check.gauges)),
                                    ('Control', _nodes_of(targets))], f'Points of {title}')
    notes = [note if len(mapped) == 1 or each.name in note else f'{each.name}: {note}'
             for each in mapped for note in each.notes]
    if len(mapped) > 1:
        notes.append('The coherence and phase drawn are those of '
                     f'{added[0]}; open another in the Project tree to see its own')
    return [v.reading(title, rows), *checks,
            *_said([*shared, *(each for one in mapped for each in one.findings)], notes),
            *plots, *places]


# ---- choosing points ------------------------------------------------------------------------


def _candidates(shapes: Any, name: str, text: str, without: Sequence[str] = ()
                ) -> tuple[list[str], np.ndarray]:
    """(nodes, shapes (points, 3, modes)) of the candidate points: those named, or every node the
    set has in all three directions, but not those in `without`."""
    from hertzforge.core.data import parse_dof

    from .parsing import parse_id_runs

    if text.strip():
        nodes = [str(k) for k in parse_id_runs(text)]
    else:
        held: dict[str, set[str]] = {}
        for dof in shapes.coordinate:
            node, direction = parse_dof(dof)
            if node is not None:
                held.setdefault(str(node), set()).add(str(direction).upper().rstrip('+-'))
        nodes = [node for node, axes in held.items() if {'X', 'Y', 'Z'} <= axes]
    nodes = [node for node in nodes if node not in without]
    if not nodes:
        raise ValueError(f'{name} has no candidate point with shapes in three directions')
    if len(nodes) > MOST_CANDIDATES:
        raise Needs(f'{count_of(len(nodes), "candidate point")} is more than '
                    f'{MOST_CANDIDATES}; name '
                    f'fewer in "{CANDIDATES.called}", such as those a sensor '
                    'can be mounted at. Suggest Gauges and Controls chooses both kinds of '
                    'point and shows where they are', 'candidates')
    phi = _phi(shapes, name, [f'{node}{axis}+' for node in nodes for axis in 'XYZ'])
    return nodes, phi.reshape(len(nodes), 3, -1)


#: what the words of the choice and the check mean, said where they are used
_CHOOSES = ('Effective Independence starts from every candidate and drops, one at a time, the point '
            'the modes can best do without')
_CONDITION_IS = ('The condition number says how well the points tell the modes apart: 1 is best, and '
                 'a large one means that two modes look nearly the same there, so that a small error '
                 'at a gauge becomes a large one in the result')
_GAIN_IS = 'The gain to a target is how many times larger an error at the gauges is there'
#: the colors of the points drawn: where it is measured, and where the test is controlled
_POINT_COLORS = {'Gauge': (31, 119, 180), 'Control': (214, 39, 40)}


def _nodes_of(dofs: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(str(parse_dof(dof)[0]) for dof in dofs))


def _placed_on(project: Any, nodes: Sequence[str]) -> str | None:
    """The geometry of the project that has all these nodes; None where none has, or where two
    have them in different places, so that neither can be said to be the one."""
    held: dict[str, np.ndarray] = {}
    for name, each in project.items():
        if type(each).__name__ != 'Geometry':
            continue
        row = {int(node): k for k, node in enumerate(each.node_id)}
        if all(node.isdigit() and int(node) in row for node in nodes):
            held[name] = np.asarray(each.node_xyz, dtype=float)[[row[int(n)] for n in nodes]]
    if not held:
        return None
    first = next(iter(held))
    return first if all(np.allclose(held[first], each) for each in held.values()) else None


def places_of(project: Any, nodes: Sequence[str]) -> list[dict[str, Any]]:
    """Where these nodes are on the article: each one's `node`, `xyz` in meters, the element group
    it is `on` and the nearest `named` coordinate system with its `distance` in meters, '' and None
    where the geometry names none. Empty where no one geometry places them all."""
    name = _placed_on(project, nodes)
    if name is None or not project[name].units_defined:
        return []
    geometry = project[name]
    row = {int(node): k for k, node in enumerate(geometry.node_id)}
    called = dict(zip(map(int, geometry.group_id), geometry.group_name, strict=True))
    on: dict[int, list[str]] = {int(node): [] for node in nodes}
    for conn, group in zip(geometry.elem_conn, geometry.elem_group, strict=True):
        for node in map(int, conn):
            if node in on and called.get(int(group)) and called[int(group)] not in on[node]:
                on[node].append(called[int(group)])
    named = [(text, np.asarray(at[3], dtype=float))
             for text, at in zip(geometry.cs_name, geometry.cs_matrix, strict=True)
             if text and not np.allclose(at[3], 0.0)]
    out = []
    for node in nodes:
        xyz = np.asarray(geometry.node_xyz, dtype=float)[row[int(node)]]
        near = min(((float(np.linalg.norm(xyz - at)), text) for text, at in named), default=None)
        out.append({'node': node, 'xyz': [float(each) for each in xyz],
                    'on': ', '.join(on[int(node)]), 'named': near[1] if near else '',
                    'distance': near[0] if near else None})
    return out


def _places_view(project: Any, kinds: Sequence[tuple[str, Sequence[str]]], title: str
                 ) -> list[dict]:
    """The points of each kind as a table of their places, and drawn on the article; nothing where
    no geometry places them."""
    nodes = list(dict.fromkeys(node for _kind, held in kinds for node in held))
    places = {each['node']: each for each in places_of(project, nodes)}
    if not places:
        return []
    from .ops_model import _geometry_view

    rows = [[kind, node, *(f'{each:.4g}' for each in places[node]['xyz']), places[node]['on'],
             places[node]['named'], '' if places[node]['distance'] is None else
             f'{places[node]["distance"]:.4g}'] for kind, held in kinds for node in held]
    name = _placed_on(project, nodes)
    picture = _geometry_view(name, project[name])
    picture['title'] = f'{title}: ' + ', '.join(
        f'{kind.lower()}s in {"blue" if kind == "Gauge" else "red"}' for kind, held in kinds if held)
    size = 0.02 * float(np.ptp(np.asarray(project[name].node_xyz, dtype=float), axis=0).max())
    picture['points'] = [*picture.get('points', ()), *({
        'xyz': np.array([places[node]['xyz'] for node in held], np.float32),
        'colors': np.tile(np.uint8(_POINT_COLORS[kind]), (len(held), 1)), 'size': size,
        'shape': 'sphere'} for kind, held in kinds if held)]
    return [v.table(title, ('Used As', 'Node', 'X [m]', 'Y [m]', 'Z [m]', 'On', 'Nearest Named Point',
                            'Away [m]'), rows), picture]


def _reason(choice: ftl.PointChoice, bands: Sequence[tuple[float, float]]) -> str:
    """Why these points: what was resolved, and how well, band by band."""
    said = ', '.join(f'{hertz(low, high)}: ' + (f'{c:.3g}' if np.isfinite(c) else
                                                    'its modes are not told apart: two or more '
                                                    'look the same at these points')
                     for (low, high), c in zip(bands, choice.band_condition, strict=True))
    short = '' if len(choice.planned) == len(choice.modes) else \
        f' (the choice could be made for {len(choice.planned)} of them)'
    return (f'Chosen by Effective Independence to tell apart the '
            f'{count_of(len(choice.modes), "mode")} the bands use{short}. {_CHOOSES}. Condition number of the shapes there: {said}. '
            f'{_CONDITION_IS}. '
            'It rests on the model\'s shapes, and says nothing of where a gauge can be mounted.')


#: what a suggestion of control points reads, in words
_TO_SUGGEST = {'source': 'the field matrix to map', 'shapes': 'the mode shapes',
               'bands': 'the frequency bands', 'rule': 'the rule for the modes'}


def suggest_controls(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """The control points Suggest offers for `project.expand_field`, a list of nodes away from
    the gauges, and the reason. Nothing is applied."""
    from hertzforge.core.data import parse_dof

    for key in ('source', 'shapes', 'bands', 'rule'):
        if not params.get(key):
            raise refused(f'Name {_TO_SUGGEST[key]} first: control points are suggested from it.',
                          detail=of_param(key))
    for key in ('source', 'shapes'):
        if params[key] not in project:
            raise refused(f'the project has no object {params[key]!r}')
    given = {'nearest': 0, 'factor': 0.0, 'count': COUNT.default, **params}
    with core_refusals():
        gauges = _square(_in_region(project, given, given['source'])[0], given['source'],
                         'acceleration')[0]
        shapes, bands = project[given['shapes']], _bands(str(given['bands']), 'the bands')
        nodes, phi = _candidates(shapes, given['shapes'], str(given.get('candidates') or ''),
                                 [str(parse_dof(dof)[0]) for dof in gauges])
        choice = ftl.choose_points(phi, int(given['count']), _modes(shapes), bands, _rule(given))
    order = (f'{given["source"]} is a reference already derived, and mapping it is the wrong '
             f'order: {MAP_FIRST}. ' if _is_reference(project[given['source']]) else '')
    chosen = [nodes[k] for k in choice.points]
    return {'value': ', '.join(chosen), 'places': places_of(project, chosen),
            'see': 'project.choose_gauges_and_controls',
            'reason': order + _reason(choice, bands) + (
                '' if all(np.isfinite(each) for each in choice.band_condition) else
                f' {count_of(given["count"], "point", verb="were")} asked for: ask for more '
                f'under "{COUNT.label}".')}


def choose_points(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.choose_gauges_and_controls`: where to put field gauges and lab control points
    (`core.field_to_lab.choose_gauges_and_controls`), with the reason. A suggestion: nothing is
    added or applied."""
    name = params['shapes']
    with core_refusals():
        shapes, bands = project[name], _bands(params['bands'], 'the bands')
        nodes, phi = _candidates(shapes, name, params['candidates'])
        picked = ftl.choose_gauges_and_controls(phi, params['gauges'], params['controls'],
                                                _modes(shapes), bands, _rule(params))
    rows = []
    for what, choice in zip(('Field gauges', 'Control points'), picked, strict=True):
        rows += [v.row(what, ', '.join(nodes[k] for k in choice.points), None, 'info'),
                 v.row(f'{what}, why', _reason(choice, bands), None, 'info')]
    rows.append(v.row('State', 'Suggested, not applied', None, 'info'))
    places = _places_view(project, [
        (kind, [nodes[k] for k in choice.points])
        for kind, choice in zip(('Gauge', 'Control'), picked, strict=True)], 'Points suggested')
    if not places:
        rows.append(v.row('Where they are', 'No geometry in the project has all of these nodes at '
                          'one place each, so they are given by number alone', None, 'warn'))
    return [v.reading(f'Points suggested from {len(nodes)} of {name}', rows), *places]


# ---- the lab test, previewed -----------------------------------------------------------------

TARGET = Param('target', 'Target, at the controls', 'enum',
               options_from='objects:specification|psd')
LAB = Param('frfs', 'Lab FRFs, drives to every gauge', 'enum', options_from='objects:frf')
COMPARED = Param('field', 'Field, at every gauge (blank: controls only)', 'enum', default='',
                 options_from='objects:psd|specification')
DRIVES = Param('method', 'Drives by', 'enum', default='all', options=(
    Option('all', 'All four, compared'), Option('pseudo_inverse', 'Pseudo-inverse'),
    Option('scaled', 'Scaled to the levels'), Option('tikhonov', 'Tikhonov'),
    Option('iterative_tikhonov', 'Iterative Tikhonov')))
WEIGHT = Param('weight', 'Tikhonov weight', 'number', default=ftl.TIKHONOV, min=0.0)
ITERATIONS = Param('iterations', 'Iterations', 'integer', default=ftl.ITERATIONS, min=1, max=1000,
                   step=1)
TOLERANCE = Param('tolerance_db', 'Tolerance', 'number', default=ftl.TOLERANCE_DB, unit='dB',
                  min=0.1, max=30.0, step=0.5)
STRESS_SHAPES = Param('shapes', 'Mode shapes, for stress', 'enum', default='',
                      options_from='objects:shape_set', required_when='stress shapes are given')
STRESS = Param('stress', 'Stress shapes (blank: no stress)', 'enum', default='',
               options_from='objects:element_shape_set',
               required_when='mode shapes are given for stress')
MOST_STRESSED = 10


def _on(f: np.ndarray, held: np.ndarray, matrix: np.ndarray, name: str) -> np.ndarray:
    """`matrix` at the lines `f`, which `held` must have."""
    at = np.clip(np.searchsorted(held, f - 1e-9 * f), 0, len(held) - 1)
    if not np.allclose(held[at], f, rtol=1e-6):
        raise ValueError(f'{name} is not on the target\'s lines')
    return matrix[at]


def _db(value: float) -> str:
    return f'{round(value, 2) + 0.0:.2f}' if np.isfinite(value) else 'not judged'


def _stress(project: Any, params: Mapping[str, Any], previews: Sequence[ftl.LabPreview],
            field: tuple[np.ndarray, list[str], np.ndarray]) -> list[dict]:
    """The rms stress each preview gives against the field's, at every element's centroid.

    Both sides are the model's: the lab's from the drives through the modes, the field's from the
    gauges, whose accelerations the elastic modes are fitted to. Refused when the gauges do not
    tell those modes apart, since no stress of theirs is then the field's."""
    from hertzforge.core.data import Psd
    from hertzforge.core.modal_response import modal_response_density

    shapes, held = project[params['shapes']], project[params['stress']]
    modes = np.flatnonzero(_modes(shapes) > 0)
    if len(held.frequency) != shapes.num_shapes or not np.allclose(
            held.frequency, shapes.frequency, rtol=1e-6, atol=1e-3):
        raise ValueError(f'{params["stress"]} does not hold the modes of {params["shapes"]}')
    f, gauges, matrix = field
    phi = _phi(shapes, params['shapes'], gauges)
    if np.linalg.matrix_rank(phi) < phi.shape[1]:
        raise ValueError(f'{count_of(len(gauges), "gauge", verb="do not")} tell the '
                         f'{count_of(phi.shape[1], "mode")} of '
                         f'{params["shapes"]} apart, so the field\'s stress is not known; keep '
                         'fewer modes or give more gauges')
    inverse = np.linalg.pinv(phi)[modes] * si_factor(UNITS['acceleration'])
    omega = 2.0 * np.pi * f
    modal = (inverse @ matrix @ inverse.T) / omega[:, None, None] ** 4
    rows = np.flatnonzero(held.point == 0)
    tensors = np.real(held.tensors('stress', rows=rows, modes=modes))
    wanted = ftl.rms_stress(f, modal, tensors)
    names = [f'Element {held.element[k]}' for k in rows]
    out = []
    for each in previews:
        n = len(each.drives)
        forces = Psd(f, np.array([each.drive[:, i, j] for i in range(n) for j in range(n)]),
                     response_dof=[a for a in each.drives for _b in each.drives],
                     reference_dof=[b for _a in each.drives for b in each.drives],
                     ordinate_dim='force**2/frequency')
        answer = modal_response_density(forces, shapes, modes=list(modes),
                                        quantity='displacement')
        lab = np.asarray(answer.ordinate).T.reshape(len(f), len(modes), len(modes))
        error = ftl.stress_error(ftl.rms_stress(f, lab, tensors), wanted, locations=names,
                                 tolerance_db=params['tolerance_db'])
        worst = np.argsort(-wanted)[:MOST_STRESSED]
        within = (f'{100 * error.share_within_db:.0f} % of {error.judged} elements within '
                  f'{error.tolerance_db:g} dB' if error.judged else 'none judged')
        out.append(v.table(
            f'Stress by {METHOD_NAMES[each.method]}: {within}',
            ('Most Stressed in the Field', 'Field rms von Mises [Pa]', 'Lab [Pa]', 'Error [dB]'),
            [[names[k], f'{wanted[k]:.4g}', f'{error.predicted[k]:.4g}', _db(error.error_db[k])]
             for k in worst]))
    return out


METHOD_NAMES = {option.value: option.label for option in DRIVES.options}


def _drive_quantity(frf: Any) -> str:
    """The quantity the drives of an FRF are, 'force' or 'voltage' say."""
    from hertzforge.core.matrix_checks import frf_matrix

    kinds = list(dict.fromkeys(kind for _dof, kind in frf_matrix(frf)[1]))
    if len(kinds) != 1:
        raise refused(f'the drives of the lab FRFs are of {len(kinds)} quantities '
                      f'({", ".join(kinds)}), so they cannot be compared')
    return kinds[0]


def _drive_peaks(preview: ftl.LabPreview, duration: float) -> dict[str, tuple[float, float]]:
    """(rms, largest peak expected in the run) of each drive, in SI, as `predict_drives` reads
    them."""
    from hertzforge.core.drive_prediction import _gaussian

    return {drive: _gaussian(preview.frequency, np.real(preview.drive[:, k, k]), duration,
                             None)[:2] for k, drive in enumerate(preview.drives)}


def _drive_rows(preview: ftl.LabPreview, kind: str, limits: station_limits.Limits, duration: float
                ) -> list[list[str]]:
    """Each drive's rms and peak with their unit, against its own limit."""
    out = []
    for drive, (level, peak) in _drive_peaks(preview, duration).items():
        limit = limits.drive_at(drive)
        out.append([drive, station_limits.written(level, kind), station_limits.written(peak, kind),
                    'None given' if limit is None else station_limits.written(limit, kind),
                    '' if limit is None else f'{100.0 * peak / limit:.0f} %',
                    'Not judged' if limit is None else 'Over' if peak > limit else 'Within'])
    return out


def _drives_asked(preview: ftl.LabPreview, kind: str, limits: station_limits.Limits,
                  duration: float) -> tuple[str, str]:
    """The largest drive of a method in words, and the drives over their limits."""
    peaks = _drive_peaks(preview, duration)
    drive = max(peaks, key=lambda each: peaks[each][1])
    over = [each for each, (_rms, peak) in peaks.items()
            if limits.drive_at(each) is not None and peak > limits.drive_at(each)]
    held = [each for each in peaks if limits.drive_at(each) is not None]
    return (f'{station_limits.written(peaks[drive][1], kind)} peak at {drive}',
            ', '.join(over) if over else 'None' if held else 'No limit given')


def _drives_said(previews: Sequence[ftl.LabPreview], kind: str, limits: station_limits.Limits,
                 duration: float) -> list[dict]:
    """What a reader has to know of the drives before anything else: the ones no shaker can give,
    and a method whose drives are many times another's, by a limit or without one."""
    peaks = {each.method: {drive: peak for drive, (_rms, peak)
                           in _drive_peaks(each, duration).items()} for each in previews}
    rows, held = [], [drive for drive in previews[0].drives if limits.drive_at(drive) is not None]
    for method, asked in peaks.items():
        over = station_limits.impossible({drive: (peak, limits.drive_at(drive))
                                          for drive, peak in asked.items()}, kind, duration)
        if over:
            rows.append(v.row(f'Impossible drives, {METHOD_NAMES[method]}', over, None, 'fail'))
    if held and not rows:
        rows.append(v.row('Drives', 'Within their limits by every method tried', None, 'pass'))
    left = [drive for drive in previews[0].drives if drive not in held]
    if left:
        rows.append(v.row('Drives not judged', ('Every one' if not held else ', '.join(left))
                          + ': no limit was given. Type what the shakers can give in Peak drive '
                          'limit, or in Limits by shaker', None, 'warn'))
    largest = {method: max(asked.items(), key=lambda pair: pair[1]) for method, asked in
               peaks.items()}
    least = min(largest, key=lambda method: largest[method][1])
    for method, (drive, peak) in largest.items():
        if peak > station_limits.MANY_TIMES * largest[least][1] > 0.0:
            rows.append(v.row(
                f'Large drives, {METHOD_NAMES[method]}',
                f'{station_limits.written(peak, kind)} peak at {drive}, '
                f'{peak / largest[least][1]:.4g} times the largest drive by '
                f'{METHOD_NAMES[least]}: matching every control this way may take drives no shaker '
                'has', None, 'warn'))
    return rows


def preview_lab_test(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.preview_lab_test`: the drives a target takes in the lab and what every gauge would
    read (`core.field_to_lab.preview_lab_test`), by one of the four methods or all, with the error
    at each gauge and, where a model gives it, in stress. Nothing is added."""
    target, lab, field_name = params['target'], params['frfs'], params['field']
    if bool(params['stress']) != bool(params['shapes']):
        raise refused('stress needs the mode shapes and the stress shapes both',
                      detail=of_param('shapes' if params['stress'] else 'stress'))
    if params['stress'] and not field_name:
        raise refused('stress is compared with the field\'s, so it needs the field',
                      detail=of_param('field'))
    duration, lasts = station_limits.runs_for(project, target, params['duration'])
    methods = ftl.METHODS if params['method'] == 'all' else (params['method'],)
    with core_refusals():
        if lab in project and hasattr(project[lab], 'reference_dof'):
            # each method holds its drives and its responses, and every one is kept to compare
            heard, driven = (len(set(of)) for of in (project[lab].response_dof,
                                                     project[lab].reference_dof))
            _room(project, [target, *([field_name] if field_name else [])], 'Predicting from',
                  ((1.6 + 1.1 * len(methods)) * (2.0 + (driven / max(heard, 1)) ** 2), 3.0),
                  heard)
        f, controls, wanted, notes = _field(project, target)
        live = np.real(np.einsum('kii->ki', wanted)).max(axis=1) > 0
        f, wanted = f[live], wanted[live]
        frf, gauges, drives = _lab_frfs(project, lab, None, f, 'acceleration')
        lost = [dof for dof in controls if dof not in gauges]
        if lost:
            raise ValueError(f'{lab} has no response at the control {", ".join(lost)}')
        judged, measured = None, None
        if field_name:
            g, dofs, held, said = _field(project, field_name)
            notes += said
            held = _on(f, g, held, field_name)
            judged = np.full((len(f), len(gauges)), np.nan)
            for k, dof in enumerate(dofs):
                if dof in gauges:
                    judged[:, gauges.index(dof)] = np.real(held[:, k, k])
            measured = (f, dofs, held)
            apart = [dof for dof in dofs if dof not in gauges]
            if apart:
                notes.append(f'{", ".join(apart)} of {field_name} has no lab FRF, so it is not '
                             'compared')
        previews = ftl.preview_lab_tests(
            f, frf, wanted, [gauges.index(dof) for dof in controls], methods,
            weight=params['weight'], iterations=params['iterations'], field=judged,
            gauges=gauges, drives=drives, tolerance_db=params['tolerance_db'], progress=hook())
        stress = _stress(project, params, previews, measured) if params['stress'] else []
    drive_of = _drive_quantity(project[lab])
    limits = station_limits.read_limits(params['shakers'], params['drive_limit'], ShakerRating(),
                                        drive_of)
    station_limits.known(limits, drives)
    if limits.rating or limits.table:
        raise refused('Preview Lab Test holds each shaker to its drive limit alone; Check '
                      'Feasibility takes its stroke, velocity, force, masses and table')
    summary, errors, taken = [], [], []
    unit = UNITS['acceleration']
    for each in previews:
        reports = [('Control', each.control_error)]
        if each.gauge_error is not None:
            reports.append(('Not controlled', each.gauge_error))
        for which, report in reports:
            errors += [[METHOD_NAMES[each.method], row['gauge'], which, _db(row['rms_db']),
                        _db(row['mean_db']),
                        f'{100 * row["lines_within"]:.0f}' if np.isfinite(row['lines_within'])
                        else 'not judged',
                        f'{row["rms_wanted"]:.4g}', f'{row["rms_predicted"]:.4g}']
                       for row in report.rows()]
        share = [f'{which.lower()} {100 * report.share_within_db:.0f} %' if report.judged else
                 f'{which.lower()} not judged' for which, report in reports]
        summary.append([METHOD_NAMES[each.method], *_drives_asked(each, drive_of, limits, duration),
                        ', '.join(share)])
        taken += [[METHOD_NAMES[each.method], *row]
                  for row in _drive_rows(each, drive_of, limits, duration)]
    of_all = [note for note in previews[0].notes if all(note in each.notes for each in previews)]
    notes += [*of_all, *(f'{METHOD_NAMES[each.method]}: {note}' for each in previews
                         for note in each.notes if note not in of_all)]
    curves = [v.spectrum(
        f'Error at each gauge, {METHOD_NAMES[each.method]}', FREQUENCY,
        v.axis('Predicted over wanted', 'dB', 'linear'),
        [v.drawable(gauge, role, f, report.error_db[:, k], x_above_zero=True)
         for role, report in (('measured', each.control_error), ('other', each.gauge_error))
         if report is not None for k, gauge in enumerate(report.gauges)], link='frequency')
        for each in previews]
    read = [target, lab, *([field_name] if field_name else []),
            *([params['shapes']] if params['stress'] else [])]
    rows = [*_drives_said(previews, drive_of, limits, duration),
            v.row('Rests on', 'a prediction, open loop, from the FRFs given; not a measurement',
                  None, 'warn'),
            v.row('Condition number, at most',
                  float(np.nanmax(np.where(np.isfinite(previews[0].condition),
                                           previews[0].condition, np.nan)))
                  if np.isfinite(previews[0].condition).any() else 'not finite', None, 'info')]
    if rests_on_simulated(project, *read):
        rows.append(v.row('Data', SIMULATED, None, 'warn'))
    if lasts:
        rows.append(v.row('Peaks', lasts, None, 'info'))
    return [v.reading(f'Lab test of {target}, predicted', rows),
            v.table('Methods', ('Method', 'Largest Drive', 'Over Its Limit',
                                f'Gauges Within {params["tolerance_db"]:g} dB'), summary),
            v.table('Drives', ('Method', 'Drive', 'Rms', 'Peak', 'Limit, Peak', 'Of the Limit',
                               'Verdict'), taken),
            *curves,
            v.table('Error by gauge', ('Method', 'Gauge', 'Used As', 'Rms Error [dB]',
                                       'Mean Error [dB]', 'Lines Within [%]', f'Wanted [{unit} rms]',
                                       f'Predicted [{unit} rms]'), errors),
            *stress, *_said([], notes)]


_ANNEX_HELP = ('The records\' matrices are averaged with their weights, the levels compressed in '
               'time and given a margin, and held to 3 dB above the highest measured. A pair '
               'whose coherence cannot be told from noise is set to zero, and a matrix that is '
               'not positive definite is repaired; each is reported.')
#: what every level change keeps, said where levels are changed
_RAISE_HELP = ('Every level change is applied to the whole matrix, with ordinary coherence and '
               'phase kept, as the annex\'s Step 10 and its example describe. Step 8 read word '
               'for word would leave the cross-spectral terms alone, which for 3 dB asked '
               'delivers 1.46 dB at the median stress point on one simulated model and 2.76 dB '
               'on another (simulated, linear, a regularized drive estimate, more controls than '
               'drives).')
#: what the outline's average leaves out, said where it is taken
_MINER_HELP = ('The records\' power is averaged by time and the time ratio applied to that, which '
               'equals a record-by-record Miner sum only when the records have the same level. '
               'How far each channel reads low, taken alone, is reported, and nothing is added for it. '
               f'{rm.AVERAGE_DIFFERENT}, and 1 to 4 dB low for 4 to 20 events of equal level.')
#: the other way to combine, said beside the outline's
_SUM_HELP = (rm.COMBINE_READING + ' No way of combining several events is chosen for you. Records '
             'can be combined by their damage-weighted sum instead. Each event\'s records are '
             'averaged first, so the answer does not depend on how many were taken. Each event\'s '
             'whole matrix is then multiplied by (its exposure / the test time)^(2/b) and the '
             'results are summed. ' + rm.DAMAGE_WEIGHTED + '. ' + rm.PUBLISHED_ALTERNATIVE
             + '. The annex\'s 3 dB cap is not applied to it. To hold it, enter how many dB above the '
             'highest measured level it may stand: blank is not held, 3 is the annex\'s own figure for its '
             'average, and the sheet says the figure and who entered it. The coherence rules act on it too, '
             'and no event\'s density is raised more than 4 times. Either way, the result gives for each channel the dB '
             'between the two and the dB of each over the level that does the events\' damage. '
             'That level is exact for one control taken alone; no single matrix gives it for '
             'every combination of controls, so the sum is a bound.')
#: what averaging does to coherence, said wherever records are combined
_PHASE_HELP = ('Where the records\' phases differ, the averaged matrix shows less coherence than a '
               'typical record, and a reference rebuilt on it inherits that; how far they agree '
               'is reported for each pair.')
#: said at the combine and shape stages, where the matrices are chosen
_ORDER_HELP = ('Where the control points are not where the gauges were, map each record\'s matrix '
               'to them first (Map Field to Control Points, listed at Reduce), and give '
               'the mapped ones here.')
_LIFT_HELP = ('Going past the annex\'s cap on its average needs a person\'s acceptance with a reason, recorded in the '
              'derivation first.')

#: said of both ways to a reference over records
_CHEAPER = (('The time grows with the number of lines and with the square of the number of '
            'controls. Give From and To as the band of the test, or reduce the records with a '
            'shorter frame for fewer lines.'), {})


def preview_reads(project: Any, scratch: Any, params: dict[str, Any]) -> None:
    """Put on a preview's copy what these operations read beside the objects picked. Which matrices
    are an event's own, and each one's exposure, follow from every derivation of the environment
    and what each made, so all of it is there, as it is and not copied: nothing here changes what
    it reads. The geometries stay as the copy chose them."""
    from hertzforge.core.geometry import Geometry

    for name, obj in list(project.items()):
        if name in scratch or isinstance(obj, Geometry):
            continue
        scratch.add(name, obj)
        for kept in ('provenance', 'made_from'):
            if name in getattr(project, kept):
                getattr(scratch, kept)[name] = copy.deepcopy(getattr(project, kept)[name])


OPERATIONS = all_whole((
    Operation(
        id='project.derive_reference_matrix', title='Derive Reference Matrix',
        workspace='specify',
        summary='A reference matrix for several shakers from measured cross-spectral matrices, '
                'by the outline of MIL-STD-810H Method 527.2 Annex E. ' + _ANNEX_HELP + ' '
                + _MINER_HELP + ' ' + _SUM_HELP + ' ' + _RAISE_HELP + ' ' + _PHASE_HELP + ' ' + _LIFT_HELP + ' '
                + _ORDER_HELP,
        params=(*_READ, COMBINE_EVENTS, EVENTS, COMBINE_BY, EXPONENT, SERVICE, TEST, MARGIN, LIFT, HOLD, *_CROSS_RULES, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=derive_reference_matrix,
        previews=True, preview_reads=preview_reads, cheaper=_CHEAPER),
    Operation(
        id='project.derive_limit_rebuild',
        title='Rebuild Matrix at a Limit (This Project\'s Own Proposal)', workspace='specify',
        summary='This project\'s own proposal, not standard practice: a statistical limit of the '
                'measured levels, with the averaged coherence and phase put back. It claims '
                'nothing of how coherence and phase spread between records. Where the '
                'limit states a coverage, ' + rm.COVERAGE_HOLDS + '. The published '
                'method is Derive Reference Matrix. ' + _PHASE_HELP + ' ' + _ORDER_HELP,
        params=(*_READ, COMBINE_EVENTS, *_LIMIT, *_CROSS_RULES, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=derive_limit_rebuild,
        previews=True, preview_reads=preview_reads, cheaper=_CHEAPER),
    Operation(
        id='project.reference_from_levels', title='Reference from Levels', workspace='specify',
        summary='A reference matrix where only the levels are known. Its cross terms are none, '
                'or one coherence and phase you enter, or those of independent drives through measured or modeled FRFs (MIL-STD-810H '
                'Method 527.2 Annex E, 4.5.5.1), or those of the least total drive power that '
                'gives the levels, correlated drives allowed (this project\'s own form), or those of '
                'the buzz test, the laboratory\'s own low-level run, measured or from FRFs, as '
                'described in Schultz and Nelson (2022). The result says which. '
                + rm.CROSS_READING + ' ' + rm.FILLS_ARE + '. ' + rm.BUZZ_HOLDS[0].upper() + rm.BUZZ_HOLDS[1:] + '. ' + rm.BUZZ_BESIDE
                + '. The least drive adds the drives\' powers in their own units, which its '
                'coherence and phase depend on. Coherence and phase from the least drive hold for '
                'those FRFs '
                'alone. Lines where the drives cannot give the levels are reported, with how far each '
                'control is missed. There, independent drives keep the nearest drives\' cross terms '
                'unless you choose none, and a person has to accept them where those drives miss a '
                f'level by over {rm.NEAREST_DRIVES_DB:g} dB. The levels are always as given. The minimum drive has none unless a person accepts '
                'the nearest.',
        params=(LEVELS, QUANTITY, ADDERS, LOW, HIGH, CROSS, FRFS, MEASURED, LOW_LEVEL, LOW_LEVEL_ORIGIN,
                DRIVE_LEVELS, UNMET, COHERENCE, PHASE, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=reference_from_levels,
        previews=True, preview_reads=preview_reads),
    Operation(
        id='project.derive_table_reference', title='Reference in Table Coordinates',
        workspace='specify',
        summary='The motions of a reference point fitted to the sensors on a rigid part, as a '
                'reference with its response transformation. Mark each motion specified, limited '
                'or free, and take the level of each specified one from the data, set it, or set '
                'it to zero. The rigid misfit at the gauges, sensors nothing checks and motions poorly '
                'resolved are reported; six sensors cannot check themselves. '
                + NOT_WHERE_NO_GAUGE + ' '
                + _PHASE_HELP + ' By the annex\'s method: ' + _MINER_HELP + ' ' + _SUM_HELP + ' ' + _RAISE_HELP
                + ' ' + _ORDER_HELP + ' ' + SIDE_FILE + ' ' + ONE_READER
                + ' A component\'s own interface motions, as a map gives them, are taken as they '
                  'are, rotations with them: leave the geometry and the reference point blank.',
        params=(FIRST, MORE, COMBINE_EVENTS, REGION, _IF_SENSORS, POINT, PRESET, *STATES, *LEVELS_SET, CEILINGS, ROTATIONS, RIGID,
                CONDITION, POOR, METHOD, _COMBINE_IF_ANNEX, *_IF_ANNEX, LIFT, HOLD,
                replace(STATISTIC, shown_with=('method', 'limit_rebuild')), *_LIMIT[1:], WEIGHTS, replace(EVENTS, shown_with=('method', 'annex')), ADDERS, AVERAGES, LOW, HIGH,
                *_CROSS_RULES, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=derive_table_reference,
        previews=True, preview_reads=preview_reads),
    Operation(
        id='project.expand_field', title='Map Field to Control Points', workspace='specify',
        summary='A field matrix taken from its gauges to the lab\'s control points through mode '
                'shapes, a model\'s prediction. Each point is left out in turn and predicted '
                'from the rest, and the model is used up to the first band where any gauge '
                'fails or could not be checked; above it, the zone\'s level or nothing. '
                'Do this before the reference is derived: ' + MAP_FIRST + '. ' + WHY_FIRST + '. '
                + 'It is strict by design: a band can fail on one gauge that barely moves there. '
                + 'How much an error at the gauges grows by at each target is always reported, and '
                + 'needs a look where the gauge error stated would be over the error allowed there, '
                + 'which the check cannot see. '
                + MEASURED_ON + ' ' + ' '.join(CHECK_LIMITS),
        params=(FIELD, MAPPED_WITH, REGION, SHAPES, CONTROLS, COUNT, CANDIDATES, BANDS, RULE, NEAREST, FACTOR, ALLOWED, GAUGE_ERROR,
                REGULARIZE, LEAVE_OUT, IN_PART, ZONE, ZONE_RECORD, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=expand_field, previews=True, preview_reads=preview_reads),
    Operation(
        id='project.choose_gauges_and_controls', title='Suggest Gauges and Controls',
        workspace='specify',
        summary='Where to put field gauges and lab control points so that they tell the modes of '
                'the bands apart, with the reason. No point is both. Nothing is applied.',
        params=(SHAPES, Param('gauges', 'Field gauges', 'integer', min=1, max=200, step=1),
                Param('controls', 'Control points', 'integer', min=1, max=200, step=1),
                BANDS, RULE, NEAREST, FACTOR,
                CANDIDATES),
        outputs=('reading', 'table', 'shape3d'), run=choose_points),
    Operation(
        id='project.preview_lab_test', title='Preview Lab Test', workspace='specify',
        summary='The drives a target takes in the lab, by one of four methods or all, and what '
                'every gauge would read, against the field; and the stress, where mode shapes and '
                'stress shapes are given. A prediction: nothing is added.',
        params=(TARGET, LAB, COMPARED, station_limits.DRIVE_LIMIT, station_limits.SHAKERS,
                station_limits.RUNS, DRIVES, WEIGHT, ITERATIONS, TOLERANCE, STRESS_SHAPES, STRESS),
        outputs=('spectrum', 'table', 'reading'), run=preview_lab_test),
    Operation(
        id='project.write_reference_folder', title='Write Reference Folder', workspace='specify',
        summary='A reference a derivation made, as the folder the random module for several '
                'shakers reads, its response transformation with it. ' + SIDE_FILE + ' '
                + ONE_READER,
        params=(DERIVED_IN, SPECIFICATION, FOLDER), outputs=('reading',),
        run=write_reference_folder),
))

assert set(ftl.METHODS) <= set(METHOD_NAMES) and 'limit_in_side_file' in KINDS
