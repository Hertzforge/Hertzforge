"""Shock events in the Specify workspace, from the validity of each measured shock to a shaped
specification and its hand-off (`core.shock_environment`).

The rich results of the mathematics (an event, a limit, a shape) are not objects of a project.
A limit's recipe holds what it was read from and how, and Shape Shock, Add Shock Margin and
Synthesize Pulse work it out again from there and refuse when it is no longer what its object
says, so a specification never rests on a limit nobody can reproduce.

Nothing here takes who accepted something as a parameter. A record that a finding rejects, a
margin below zero and a clipped pulse are used only when a person accepted the condition by name
in the derivation (`_accepted`)."""

from __future__ import annotations

import copy
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from hertzforge.core import shock_environment as se
from hertzforge.core.derivation import (
    MARKING,
    _screened_of,
    acceptance_of,
    being_replayed,
    marks_of,
)
from hertzforge.core.environment import content_hash
from hertzforge.core.fatigue import Q_RANGE
from hertzforge.core.field_limit import tolerance_factor
from hertzforge.core.memory import refuse_over
from hertzforge.core.mission import Acceptance
from hertzforge.core.ranges import hertz, low_to_high
from hertzforge.core.replication_condition import ends_findings
from hertzforge.core.screen_record import samples_of
from hertzforge.core.specify_findings import (
    ACTIONS,
    KINDS,
    NAMED,
    FindingName,
    SpecifyFinding,
    as_one,
    first_few,
    key_of,
    ways_out,
)
from hertzforge.core.wording import agreeing, count_of, unmarked
from hertzforge.io import shock_record

from . import acting, stated_band, typed_units
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .folded import FOLDED_AT, one_text
from .made_names import after, of_several
from .op_progress import hook
from .ops_environment import INSIDE, step_of, value_words
from .ops_generate import (
    DRAWN,
    FREQUENCY,
    HALF_CYCLES,
    SYNTHESIS_RATE,
    TIME,
    _dofs,
    _synthesis_spectrum,
)
from .ops_sine_shock import STROKE_RATINGS, _positive, _trace
from .ops_specify import (
    ADDERS,
    CONFIDENCE,
    COVERAGE,
    SIGMA,
    STATISTIC,
    WEIGHTS,
    K,
    listed_sources,
    made_here,
    typed_dof,
)
from .ops_specify_random import (
    ALLOWED,
    one_alone,
    own_preset,
    put_findings,
    source_terms,
    stated_for_many,
    statistic_kept,
    term_presets,
)
from .parsing import both_ends, in_order
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .redo import in_place_of, replaceable
from .screened_samples import by_dof, little_of
from .stated_terms import applied, below_zero, left_as_measured
from .unused_params import unused
from .waterfalls import unit_text
from .whole_steps import all_whole

SOURCE = Param('source', 'Measured shocks', 'enum', options_from='objects:time_history')
#: the other records, a name to a line, read with the first as one set
MORE = Param('more', 'With (blank: the first alone)', 'string', default='')
DOFS = Param('dofs', 'Channels (blank: all)', 'string', default='')
TABLE = Param('table', 'With a table', 'enum', options_from='objects:shock_specification',
              default='')
#: the grid has no default in the mathematics, so it has none here: it is chosen
GRID = Param('per_octave', 'Frequency grid', 'enum', options=(
    Option('12', '1/12 octave'), Option('6', '1/6 octave')))
Q = Param('q', 'Q', 'number', default=10.0, min=Q_RANGE[0], max=Q_RANGE[1], step=1.0)
LOW = Param('low', 'From (0: the lowest the events hold)', 'number', default=0.0, unit='Hz',
            min=0.0, step=5.0)
HIGH = Param('high', 'To (0: a tenth of the sample rate; a fifth of it at most)', 'number',
             default=0.0, unit='Hz', min=0.0, step=100.0)
PYROSHOCK = Param('pyroshock', 'Pyroshock', 'boolean', default=False)
FULL_SCALE = Param('full_scale', 'Range where the channel table states none (0: not known)',
                   'number', default=0.0, min=0.0, unit='m/s²', quantity='acceleration')
KNOWN_CHANGE = Param('known_change', 'Velocity change the event had (blank: none)', 'string',
                     default='', unit='m/s', quantity='velocity', reads=(
                         'or type the unit, "100 in/s", or "1Z+ 100 in/s, 2Z+ -1 m/s"'))
CREST = Param('crest', 'Crest factor of the duration', 'number', default=se.CREST, min=1.01,
              step=0.5)
READ = (SOURCE, MORE, DOFS, GRID, Q, LOW, HIGH, PYROSHOCK, FULL_SCALE, KNOWN_CHANGE, CREST)
AFRESH = Param('afresh', 'Start afresh: drop what was stated and decided before', 'boolean',
               default=False)

FLOOR = Param('floor', 'Floor', 'enum', default='', options=(
    Option('', 'None'),
    *(Option(name, f'{name}: {each.over_mean_db:g} dB over the log mean', help=(
        f'{each.reference}: the least the maximum predicted shock may stand over the log mean. It '
        'is a statistical limit and not a workmanship spectrum.'))
      for name, each in se.SHOCK_FLOORS.items())))
REJECT = Param('reject', 'Leave out', 'string', default='', multiline=True)
RESTORE = Param('restore', 'Use although rejected', 'string', default='', multiline=True)
BAND_LOW = Param('band_low', 'Limit from (0: the widest valid band)', 'number', default=0.0,
                 unit='Hz', min=0.0, step=5.0)
BAND_HIGH = Param('band_high', 'Limit to (0: the widest valid band)', 'number', default=0.0,
                  unit='Hz', min=0.0, step=100.0)

EACH = Param('limits', 'Take', 'enum', default='pooled', options=(
    Option('pooled', 'One limit over every channel read'),
    Option('each', 'A limit for each channel, for a test controlled at several')))

LIMIT = Param('limit', 'Shock limit', 'enum', options_from='verb:shape_shock')
SLOPE = Param('slope', 'Slope', 'enum', default='playable', options=(
    Option('playable', 'The closest of 6, 9 and 12 dB per octave'),
    *(Option(f'{s:g}', f'{s:g} dB per octave') for s in se.SLOPES),
    Option('fitted', 'Fitted: may have no pulse over about 12'),
    Option('straight', 'Straight lines of any slope, through the points allowed')))
#: no default: how many are enough is not known
POINTS = Param('points', 'Points allowed, the ends too', 'integer', default=None, min=2, max=20,
               step=1, shown_with=('slope', 'straight'),
               required_when='the shape is straight lines of any slope')
COVER_LOW = Param('band_low', 'Band the profile covers, from (0: the limit\'s)', 'number',
                  default=0.0, unit='Hz', min=0.0, step=5.0)
COVER_HIGH = Param('band_high', 'Band the profile covers, to (0: the limit\'s)', 'number',
                   default=0.0, unit='Hz', min=0.0, step=100.0)
TOLERANCE = Param('tolerance', 'Tolerance', 'enum',
                  options=tuple(Option(name, name) for name in se.TOLERANCES))
#: a module holds one band over all of a target, and three of the documents widen theirs
WIDENING = Param('widening', 'Where the tolerance widens with frequency', 'enum', default='keep',
                 options=(
    Option('keep', 'Keep it as the document has it; a module is given its tightest band'),
    Option('tightest', 'Hold its tightest band at every frequency')))
DOF = Param('dof', 'Written at DOF (blank: the channels\' one)', 'string', default='',
            required_when='the limit is of more than one channel')

SPECIFICATION = Param('specification', 'Shock specification', 'enum',
                      options_from='objects:shock_specification')
MARGIN = Param('margin_db', 'Margin', 'number', unit='dB', step=1.0)
WHY = Param('why', 'Why', 'string', default='')
SHOCKS = Param('shocks', 'Shocks to run on each axis (0: not stated)', 'integer', default=0, min=0,
               step=1)
DIRECTIONS = Param('directions', 'Run them', 'enum', default='both', options=(
    Option('both', 'Each way: that many in the positive and in the negative direction'),
    Option('one', 'One way: that many in one direction')))

#: where each frequency grid is stated
GRIDS = {12: 'MIL-STD-810H, Method 516.8, 4.2.2.2',
         6: 'NASA-STD-7003A, 4.8; SMC-S-016, Table 4.7-1'}
LEVEL = v.axis('Peak response', unit_text('acceleration'), 'log')


# ---- what a person accepted ----------------------------------------------------------------


def _accepted(project: Any, params: Mapping[str, Any], condition: str) -> Acceptance | None:
    """Who accepted a condition by name in the derivation this is a step of, or, in a replay,
    in the record replayed (`core.derivation.acceptance_of`)."""
    name = params.get('derivation') or ''
    held = acceptance_of(project[name] if name else None, condition, project)
    return None if held is None else Acceptance(held['by'], held['text'])


def _asked(what: str, conditions: Iterable[str], field: str = '') -> Exception:
    """The refusal of what only a person's acceptance allows, naming what clears it."""
    return refused(f'{what}. Run it as a step of a derivation in which a person accepted, by '
                   'name with Accept a Finding: '
                   + '; '.join(f'"{unmarked(each)}"' for each in conditions),
                   detail=of_param(field) if field else None)


def _hash(project: Any, name: str) -> str:
    """The start of an object's content hash: a condition names what it was accepted for, so
    accepting it does not accept what the object becomes."""
    return content_hash(project[name])[:8]


# ---- reading the events --------------------------------------------------------------------


@dataclass(frozen=True)
class Read:
    """One event read: the record it is in, which of its events it is, counting from 1, and
    the event. A table is read as one event of itself."""

    source: str
    number: int
    event: se.ShockEvent


def _called(source: str, what: str) -> str:
    """What is made of `source`, by name: without the marks its copy is named for, and with a word
    the two share said once, 'Stage Shock limit' of 'Stage Shock with shocks'."""
    source = re.sub(r' with shocks(?= \(\d+\)$|$)', '', source)
    first, _space, rest = what.partition(' ')
    return after(source, rest if source.lower().split()[-1:] == [first] else what)


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.split('\n') if line.strip()]


def _sources(project: Any, params: Mapping[str, Any]) -> list[str]:
    from hertzforge.core.data import TimeHistory

    names = [params['source'], *_lines(params.get('more') or '')]
    for name in names:
        if name not in project:
            raise refused(f'the project has no object {name!r}')
        if not isinstance(project[name], TimeHistory):
            raise refused(f'{name} is not a time history')
        if names.count(name) > 1:
            raise refused(f'{name} is named twice')
    return names


def _tables(project: Any, params: Mapping[str, Any]) -> list[str]:
    """The table a limit takes beside the measured shocks, if it takes one: a specification read
    from a table, and not one made here from measured shocks, which would count them twice."""
    from hertzforge.io.spectrum_tables import is_inherited

    name = params.get('table') or ''
    if not name:
        return []
    inside = params.get('derivation') or ''
    # what a step here made is not a table, whatever it was made of
    listed = (None if inside and name in made_here(project, inside)
              else listed_sources(project, inside).get(name))
    if listed is not None and listed['class'] != 'table':
        raise refused(f'{name} is listed as {listed["class"]}, and a spectrum with no time '
                      'history behind it is a table: list it as one')
    if name in project.provenance or not (listed or is_inherited(project[name])):
        raise refused(f'{name} was not read from a table. Pick the records it was made from '
                      'instead, or list it in the event as a table', detail=of_param('source'))
    return [name]


def _changes(text: str) -> float | dict[str, float] | None:
    """'2.5' for every channel, or '1Z+ 2.5, 2Z+ -1' for each named, in m/s."""
    pieces = [piece.split(maxsplit=1) for piece in text.replace('\n', ',').split(',')
              if piece.strip()]

    def one(change: str) -> float:
        return typed_units.quantity(change, 'm/s', KNOWN_CHANGE.label)

    try:
        if len(pieces) == 1 and re.match(r'[-+.\d]+(?:[eE][-+]?\d+)?$', pieces[0][0]):
            return one(' '.join(pieces[0]))
        out = {dof: one(change) for dof, change in pieces}
    except ValueError:
        raise bad_request('a velocity change is a number, or a channel and a number each: '
                          '"1Z+ 2.5, 2Z+ -1"') from None
    if len(out) != len(pieces):
        raise bad_request('a channel has two velocity changes')
    return out or None


def _reading(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """How the events are read, as plain values a limit's recipe can hold."""
    return {'sources': _sources(project, params), 'tables': _tables(project, params),
            'dofs': list(_dofs(params['dofs']) or ()),
            'per_octave': int(params['per_octave']), 'q': params['q'], 'low': params['low'],
            'high': params['high'], 'pyroshock': params['pyroshock'],
            'full_scale': params['full_scale'],
            'known_change': _changes(params['known_change']), 'crest': params['crest']}


def _acceleration(history: Any) -> list[str]:
    return [str(dof) for dof, dim in zip(history.response_dof, history.ordinate_dim, strict=True)
            if dim == 'acceleration']


def _ranges(project: Any, name: str, typed: float) -> tuple[dict[str, float], list[str]]:
    """The range of each acceleration channel of a record in m/s²: the one its channel table
    states, or the one typed where it states none; and what to say of it."""
    from hertzforge.core.overload import table_full_scales

    history = project[name]
    found = project.channel_table_for(name)
    stated: dict[str, float] = {}
    if found is not None:
        scales = table_full_scales(found[1], history).full_scales
        stated = {str(history.response_dof[i]): float(scale) for i, scale in enumerate(scales)
                  if history.ordinate_dim[i] == 'acceleration' and np.isfinite(scale)}
    absent = [dof for dof in _acceleration(history) if dof not in stated]
    if typed > 0.0 and not absent:
        return stated, [(f'{name}: the range typed, {typed:.4g} m/s², was not used: its channel '
                        'table states the range of every channel')]
    if typed > 0.0:
        return {**stated, **dict.fromkeys(absent, typed)}, [
            (f'{name}: the range of {", ".join(absent)} is the one typed, {typed:.4g} m/s²; no '
            'channel table states it')]
    return stated, [] if not absent else [
        (f'{name}: the full-scale range of {", ".join(absent)} is not stated, so clipping '
        'there was looked for by the shape of the peaks alone')]


def _titled(notes: Sequence[str]) -> list[str]:
    """A limit's notes with each kind of finding in them by its title."""
    return [re.sub(r'[a-z]+(?:_[a-z]+)+', lambda m: KINDS[m[0]][0].lower() if m[0] in KINDS
                   else m[0], note) for note in notes]


def _windows(project: Any, name: str) -> list[Any]:
    windows = list(project[name].shocks or ())
    if not windows:
        raise refused(f'{name} has no shocks marked: detect or mark them first '
                      'with Propose Shocks, Detect Shocks or Mark Shock')
    return windows


def _read_over(project: Any, held: Mapping[str, Any]) -> tuple[float, float]:
    """The band every event is read over: the one held, or from the longest cycle the shortest
    event holds to a tenth of the lowest sample rate."""
    names = held['sources']
    low = held['low'] or max(1.0, *(1.0 / (each.stop - each.start)
                                    for name in names for each in _windows(project, name)))
    return low, held['high'] or min(float(project[name].sample_rate) for name in names) / 10.0


def _was_taken(found: SpecifyFinding) -> bool:
    """In a replay, whether the step replayed used the record of a finding: one accepted after the
    step left its record out of it. Outside a replay, always."""
    replayed = being_replayed()
    if replayed is None:
        return True
    held = [SpecifyFinding.from_dict(f) for entry in
            replayed.record.steps[replayed.step].get('quality', ()) for f in entry.get('findings', ())]
    return any(f.key == found.key and f.default_action == 'keep' for f in held)


def _put_back(project: Any, held: dict[str, Any], params: Mapping[str, Any] | None,
              reads: Sequence[Read]) -> list[str]:
    """What rejects a record until somebody says that the record is right with it: a velocity the
    event had, a shift or a flat top that is the article's. A person who accepts the finding by
    name says so, and the record is used from then on, unless another finding rejects it still.
    Which ones is kept in `held`, by record, event and channel, and its kind where it is no
    velocity, for what reads the events again by a limit's recipe, which gives no `params`. What
    to say of them."""
    taken = {(*at, 'net_velocity'): by for *at, by in held.get('velocities', ())}
    taken |= {tuple(at): by for *at, by in held.get('taken', ())}
    put, notes = [], []
    for each in reads:
        if each.source not in held['sources']:          # a table has no fault of its own
            continue
        for k, found in enumerate(each.event.findings):
            if found.default_action != 'reject_channel' or not _may_be_right(found):
                continue
            at = (held['sources'].index(each.source), each.number, found.channel_name, found.kind)
            if params is not None and (who := _accepted(project, params, found.name)) \
                    and _was_taken(found):
                taken[at] = who.by
            if at in taken:
                each.event.findings[k] = replace(found, default_action='keep', actions=tuple(
                    action for action in found.actions if action != 'keep'))
                put.append((each.event, found, taken[at]))
    for event, found, by in put:
        of = se.at_dof(event.name, found.channel_name)
        notes.append(
            f'{of}: "{found.title}" is accepted by {by}, and the record is still left out for '
            f'{_titles(event, found.channel_name)}' if found.channel_name in event.rejected else
            f'{of} is used with the velocity it ends at, accepted by {by}'
            if found.kind == 'net_velocity' else
            f'{of} is used as it is, "{found.title}" accepted by {by}')
    for key, those in (('velocities', [[*at[:3], by] for at, by in taken.items()
                                       if at[3] == 'net_velocity']),
                       ('taken', [[*at, by] for at, by in taken.items()
                                  if at[3] != 'net_velocity'])):
        if those:
            held[key] = those
    return list(dict.fromkeys(notes))


def _may_be_right(found: SpecifyFinding) -> bool:
    """Whether a finding that rejects a record may be of the event and not of the measurement."""
    return found.kind == 'net_velocity' or bool({'keep', 'accept_by_name'} & set(found.actions))


def _events(project: Any, held: dict[str, Any], params: Mapping[str, Any] | None = None
            ) -> tuple[list[Read], list[str]]:
    """Every event of the records, read alike over one band, and what to say of the reading.
    With a step's `params`, what a person accepted in its derivation is looked up."""
    names = held['sources']
    windows = {name: _windows(project, name) for name in names}
    measured = {name: _acceleration(project[name]) for name in names}
    everywhere = {dof for each in measured.values() for dof in each}
    change = held['known_change']
    named = [*held['dofs'], *(change if isinstance(change, Mapping) else ())]
    absent = sorted(set(named) - everywhere)
    if absent:
        raise refused(f'no acceleration channel is at {", ".join(absent)}')
    low, high = _read_over(project, held)
    with core_refusals():
        for name in names:
            # before any is read: every event's velocity checks are kept to the end
            rate, size = project[name].sample_rate, len(project[name].abscissa)
            events = [min(last - first, size) for first, last in (
                each.bounds(rate) for each in windows[name])]
            refuse_over(se.memory_to_reduce(size, len(held['dofs'] or measured[name]), events),
                        f'Reading {count_of(len(events), "event")} of {name}, '
                        f'{count_of(sum(events), "sample")} in all,',
                        'Mark shorter events, or take fewer channels')
    out, notes = [], []
    for name in names:
        got, passed = by_dof(project, name, held['dofs'])
        notes += passed
        history = got.history
        dofs = [dof for dof in _acceleration(history)
                if not held['dofs'] or dof in held['dofs']]
        if masked := got.said(name):
            notes.append(f'{masked}: an event with some of it inside is not read there')
        if not dofs:
            notes.append(f'{name} has none of the channels named and was not read')
            continue
        ranges, said = _ranges(project, name, held['full_scale'])
        notes += said
        at = {str(dof): k for k, dof in enumerate(project[name].response_dof)}
        for k, window in enumerate(windows[name], 1):
            with core_refusals():
                out.append(Read(name, k, se.reduce_event(
                    history, window, per_octave=held['per_octave'], q=held['q'], low=low,
                    high=high, name=f'{name} event {k}', dofs=dofs,
                    full_scale={dof: ranges[dof] for dof in dofs if dof in ranges},
                    known_change=({dof: change[dof] for dof in dofs if dof in change}
                                  if isinstance(change, Mapping) else change),
                    crest=held['crest'], pyroshock=held['pyroshock'])))
            out[-1].event.findings.extend(
                found for dof in dofs for found in little_of(
                    project, name, [at[dof]], 'What is read of the event', 'the window',
                    window.bounds(float(history.sample_rate)), called=f'{name} event {k}', dof=dof))
    for name in held.get('tables', ()):
        with core_refusals():
            out.append(Read(name, 1, se.table_event(
                project[name], per_octave=held['per_octave'], q=held['q'], low=low, high=high,
                name=name, dofs=held['dofs'] or None)))
    notes += [f'{each.event.name}, {said}' for each in out for said in each.event.not_judged]
    notes += _put_back(project, held, params, out)
    return out, notes


def _titles(event: se.ShockEvent, dof: str, rejecting: bool = True) -> str:
    return ', '.join(dict.fromkeys(f.title for f in event.findings if f.channel_name == dof
                                   and (not rejecting or f.default_action == 'reject_channel')))


def _held_against(event: se.ShockEvent, dof: str) -> list[str]:
    """What a person who uses a rejected record accepts: what rejects it, and what would hold
    an issue all the same."""
    return list(dict.fromkeys(f.title for f in event.findings if f.channel_name == dof and (
        f.default_action == 'reject_channel' or f.severity == 'blocks'
        and not (f.default_action == 'keep' and KINDS[f.kind][1] == 'reject_channel'))))


def _use_although(project: Any, each: Read, dof: str) -> str:
    """The name under which a person accepts that a rejected record is used, whole."""
    held = _held_against(each.event, dof)
    mark = _hash(project, each.source)
    return FindingName(
        f'Use {each.event.name}, {dof} although rejected: {", ".join(held)} ({mark})',
        key_of('use_rejected', each.event.name, dof, sorted(
            {f.kind for f in each.event.findings if f.title in held}), mark))


def _presets(held: Mapping[str, Any]) -> list[dict[str, Any]]:
    count = held['per_octave']
    return [{'name': f'SRS at 1/{count} octave', 'reference': GRIDS[count],
             'sets': {'per_octave': count}}]


def _quality(reads: Sequence[Read], notes: Sequence[str]) -> list[dict[str, Any]]:
    """What a step rests on, an entry per record: its channels, its findings, the bands under
    the noise and how its spectra were read."""
    out = []
    for name in dict.fromkeys(each.source for each in reads):
        events = [each.event for each in reads if each.source == name]
        bands: dict[str, list[list[float]]] = {}
        for event in events:
            for f in event.findings:
                if f.kind == 'noise_floor':
                    bands.setdefault(f.channel_name, []).extend([list(b) for b in f.bands])
        settings = events[0].settings
        out.append({
            'record': name, 'channels': events[0].dofs,
            'findings': [f.as_dict() for event in events for f in event.findings],
            'bands_not_valid': bands,
            'durations': {se.at_dof(event.name, dof): {'concentrated': took.concentrated,
                                                   'effective': took.effective}
                          for event in events for dof, took in event.durations.items()
                          if took is not None},
            'srs': {key: settings[key] for key in ('q', 'per_octave', 'low', 'high')},
            'notes': [said for said in notes if said.startswith((f'{name}:', f'{name} event ', f'{name}, '))]})
    return out


# ---- what is shown -------------------------------------------------------------------------


def _spans(finding: SpecifyFinding) -> str:
    said = [f'{low_to_high(a, b):.6g} s' for a, b in finding.times]
    return '; '.join(said + [hertz(a, b) for a, b in finding.bands])


def _in_one(rows: Iterable[Sequence[str]], at: int) -> list[list[str]]:
    """The rows that differ in this one cell alone as one row, with what each has there."""
    out: dict[tuple[str, ...], list[str]] = {}
    for row in rows:
        out.setdefault((*row[:at], '', *row[at + 1:]), []).append(row[at])
    return [[*key[:at], '; '.join(dict.fromkeys(filter(None, held))), *key[at + 1:]]
            for key, held in out.items()]


def _few(names: Sequence[str]) -> str:
    """The first few of some records by name, and how many more; "event, channel" is one name."""
    more = len(names) - NAMED
    return '; '.join(names[:NAMED]) + (f' and {more} more' if more > 0 else '')


def _once(notes: Iterable[str], records: Iterable[str]) -> list[str]:
    """A note said of several records or events alike as one, with how many and which others."""
    names = '|'.join(re.escape(each) for each in sorted(set(records), key=len, reverse=True))
    subject = re.compile(rf'(?:{names})(?: event \d+)?(?:, [^\s,:;]+(?=[ :])| \w+[+-](?=[ :]))?'
                         r'(?=[ ,:])')
    alike: dict[str, list[tuple[str, str]]] = {}
    for note in dict.fromkeys(notes):
        found = subject.match(note) if names else None
        of = found.group() if found else ''
        alike.setdefault(note[len(of):] if of else note, []).append((of, note))
    return [held[0][1] if len(held) == 1 else
            f'{held[0][1].rstrip(".")}. The same holds for {len(held) - 1} more, '
            f'{len(held)} in all: {_few([of for of, _note in held[1:]])}'
            for held in alike.values()]


def _findings(title: str, findings: Iterable[SpecifyFinding]) -> dict[str, Any]:
    """A row per finding; one of several channels or events alike is one row, with how many."""
    rows = []
    for f in findings:
        size = '' if f.measured is None else ' '.join(
            x for x in (f'{f.measured:.4g}', f.unit, f.measure) if x)
        rows.append([f.record_name, f.channel_name, f.title, size,
                     f.against, _spans(f), f.effect,
                     ACTIONS[f.default_action], ' '.join(ACTIONS[each] for each in f.actions),
                     'Yes' if f.person_only else 'No'])
    return v.table(title, ('Event', 'Channel', 'Finding', 'Size', 'Against', 'Where', 'Effect',
                           'By default', 'Also allowed', 'A person must choose', 'Records'), _alike([
        # every channel named is of every event named
        [*row, str(len(row[0].split('; ')) * len(row[1].split('; ')))]
        for row in _in_one(_in_one(rows, 1), 0)]))


def _alike(rows: Sequence[list[str]]) -> list[list[str]]:
    """Rows of one kind of finding that differ in where they are and in their numbers alone as one
    row, from `FOLDED_AT` of them, with the range of each number."""
    groups: dict[tuple[str, ...], list[list[str]]] = {}
    for row in rows:
        _event, _channel, kind, _size, against, _where, _effect, *rest, _count = row
        groups.setdefault((kind, against, *rest), []).append(row)
    out = []
    for held in groups.values():
        size, effect = (one_text([row[k] for row in held]) for k in (3, 6))
        if len(held) < FOLDED_AT or size is None or effect is None:
            out += held
            continue
        events, channels = (_few(list(dict.fromkeys(
            each for row in held for each in row[k].split('; ')))) for k in (0, 1))
        out.append([events, channels, held[0][2], size, held[0][4], 'Each at its own', effect,
                    *held[0][7:-1], str(sum(int(row[-1]) for row in held))])
    return out


def _of_peak(value: float, peak: float) -> str:
    """A velocity as a table has it: nothing where it is under a thousandth of the event's
    peak, which is the rounding of the integration and no velocity of the event."""
    return '0' if abs(value) < 1e-3 * abs(peak) else f'{value:.4g}'


def _durations(reads: Sequence[Read]) -> dict[str, Any]:
    rows = []
    for each in reads:
        event = each.event
        for dof in event.dofs:
            took, check = event.durations[dof], event.velocity[dof]
            rows.append([
                event.name, dof, 'Rejected' if dof in event.rejected else
                'Not known' if event.shock is None else 'Valid',
                *(('', '', '') if took is None else (
                    f'{1e3 * took.concentrated:.4g}', f'{1e3 * took.effective:.4g}',
                    f'{took.peak:.4g}')),
                *(('', '') if check is None else (
                    _of_peak(check.velocity_change, check.peak_velocity),
                    _of_peak(check.end_velocity, check.peak_velocity)))])
    crest = next((each.event.settings['crest'] for each in reads
                  if each.event.shock is not None), se.CREST)
    # two durations with one letter each: each says what it is the length of
    return v.table('Events', ('Event', 'Channel', 'Validity',
                              f'TE, the part over a crest factor of {crest:g} under the peak [ms]',
                              'Te, the part over the noise [ms]', 'Peak [m/s²]', 'Velocity change [m/s]', 'Velocity at the end [m/s]'),
                   rows)


def _curves(events: Sequence[se.ShockEvent], used: Sequence[tuple[str, str]] | None = None,
            kind: str = 'maximax') -> list[dict[str, Any]]:
    """Every record's SRS of a kind, one that is not used saying so in its name."""
    out = []
    for event in events:
        srs = event.spectra[kind]
        for i, dof in enumerate(event.dofs):
            out_of_it = (dof in event.rejected if used is None else (event.name, dof) not in used)
            if np.isfinite(srs.ordinate[i]).all():
                out.append(_positive(se.at_dof(event.name, dof) + (' (left out)' if out_of_it else ''),
                                     'other' if out_of_it else 'measured', srs.abscissa,
                                     srs.ordinate[i]))
    return out


def _specified(name: str, spec: Any) -> list[dict[str, Any]]:
    """A shock specification with its bands: a line for each control, named, where it has several."""
    x = np.asarray(spec.abscissa, dtype=float)
    controls = [f', {dof}' for dof in spec.response_dof] if len(spec.response_dof) > 1 else ['']
    out = [_positive(f'{name}{of}', 'reference', x, np.real(spec.ordinate[k]))
           for k, of in enumerate(controls)]
    for key, label, role in (('warning_lower', 'Inner band, lower', 'tolerance'),
                             ('warning_upper', 'Inner band, upper', 'tolerance'),
                             ('abort_lower', 'Outer band, lower', 'abort'),
                             ('abort_upper', 'Outer band, upper', 'abort')):
        if key in spec.limits:
            out += [_positive(f'{label}{of}', role, x, np.real(spec.limits[key][k]))
                    for k, of in enumerate(controls)]
    return out


def _said(notes: Iterable[str], records: Iterable[str] = ()) -> list[dict[str, Any]]:
    rows = v.notes(_once(notes, records), 'warn')
    return [v.reading('Notes', rows)] if rows else []


# ---- screen --------------------------------------------------------------------------------


def _one_line(value: Any) -> str:
    return str(value).replace('\n', '; ') or 'blank'


def _worded(param: Param, value: Any) -> str:
    """A value in a sentence, as its form shows it: Yes for True, 20 Hz for 20.0."""
    if value == '' or (isinstance(value, str) and param.type != 'enum'):
        return _one_line(value)
    return value_words(param, value)


def _lines_about(text: str, names: Sequence[str], known: Iterable[str]) -> str:
    """The lines of a parameter written by record ("name event 1, channel", "name: value") that
    are about these records, and those about none of the `known` ones, a class say."""
    def about(line: str) -> str | None:
        return max((name for name in known
                    if line.startswith((f'{name} event ', f'{name}, ', f'{name}:'))
                    or line == name), key=len, default=None)

    known = list(known)
    return '\n'.join(line for line in _lines(text) if about(line) in (None, *names))


# ---- finding the shocks ----------------------------------------------------------------------

RISE = Param('rise_db', 'Threshold over the background (0: the rule\'s)', 'number', default=0.0,
             unit='dB', min=0.0, max=120.0, step=1.0)
THRESHOLD = Param('threshold', 'Or the threshold as an rms level (0: none)', 'number',
                  default=0.0, min=0.0, unit='m/s²', quantity='acceleration')
BACKGROUND = Param('floor', 'Background rms (0: read from the record)', 'number', default=0.0,
                   min=0.0, unit='m/s²', quantity='acceleration')
SEPARATION = Param('separation', 'Least separation', 'number', default=se.MERGE, unit='s',
                   min=0.001, step=0.01)
SHORTEST = Param('shortest', 'Least duration', 'number', default=se.MIN_DURATION, unit='s',
                 min=0.0001, step=0.001)
LONGEST = Param('longest', 'Said to be long from', 'number', default=se.LONG_EVENT, unit='s',
                min=0.01, step=0.1)
LEAD = Param('lead', 'Kept ahead of each', 'number', default=se.EVENT_LEAD, unit='s', min=0.0,
             step=0.01)
TAIL = Param('tail', 'Kept after each', 'number', default=se.EVENT_TAIL, unit='s', min=0.0,
             step=0.01)
WINDOW = Param('window', 'Running rms over', 'number', default=se.FIND_WINDOW, unit='s',
               min=0.0005, step=0.001)
ACCEPT = Param('accept', 'Mark', 'enum', default='', options=(
    Option('', 'None: only propose'),
    Option('clear', 'By the rule: every event nothing is said against'),
    Option('listed', 'The events listed')))
LISTED = Param('events', 'Events, "1, 3"', 'string', default='',
               suggest='project.suggest_shock_events', shown_with=('accept', 'listed'))
PROPOSE, SEVERAL = 'project.propose_shocks', 'project.propose_shocks_of_several'
#: the operations that find the events of a record, by the same sizes
FINDING = tuple(sorted(MARKING))
#: the sizes a person may state, 0 where the rule is left to find them
STATED = (RISE, THRESHOLD, BACKGROUND)
#: two ways to state one thing: stating one drops the other, kept from an earlier step
EITHER = {RISE.name: THRESHOLD.name, THRESHOLD.name: RISE.name}
#: the sizes of the rule that finds the events
FOUND_BY = (*STATED, SEPARATION, SHORTEST, LONGEST, LEAD, TAIL, WINDOW)
FIND = (SOURCE, DOFS, *FOUND_BY, FULL_SCALE)


def _not_data(project: Any, name: str, typed: float) -> tuple[Any, list[str], dict[str, str]]:
    """The mask of a record, what to say of it, and {DOF: why} of the channels its screen left
    out: the screen's own mask where Screen Data made one, else the same checks made here."""
    from hertzforge.core import screen_record, screening

    history = project[name]
    dofs = [str(each) for each in history.response_dof]
    held = screen_record.screen_of(history)
    if held is not None:
        whole = screen_record.left_out(held)
        if whole:
            raise refused(f'{name} is not used: {whole}')
        return screen_record.mask_of(held), [], {
            dofs[i]: why for i, why in screen_record.channels_out(held).items()}
    ranges, said = _ranges(project, name, typed)
    scales = [ranges.get(dof, np.nan) if dim == 'acceleration' else np.nan
              for dof, dim in zip(dofs, history.ordinate_dim, strict=True)]
    # clipping first, so that a clipped top is not read as a flat run
    mask = screening.check_clipping(history, None, full_scale=scales, signal='transient').mask
    missing = screening.check_missing(history, mask).mask
    if missing is not None:
        mask = missing if mask is None else mask.union(missing)
    return mask, [(f'{name} was not screened by Screen Data; lost, flat and clipped samples were '
                  'looked for here'), *said], {}


def _as_found(name: str) -> dict[str, Any]:
    """What the step being run again resolved of this record, as `propose_events` takes it: each
    channel's background and threshold, and how they were read. Empty outside a replay."""
    replaying = being_replayed()
    if replaying is None:
        return {}
    step = replaying.record.steps[replaying.step]
    held = next((entry for entry in step.get('quality', ()) if 'backgrounds' in entry
                 and (step['operation'] == PROPOSE or entry['record'] == name)), None)
    if step['operation'] not in FINDING or held is None:
        return {}
    return {'resolved': held['backgrounds'],
            'estimator': held.get('estimator', se.QUIETEST_TENTH)}


def _proposals(project: Any, params: Mapping[str, Any]) -> tuple[se.ProposedEvents, list[str]]:
    """The events proposed in a record and what to say of the reading."""
    (name,) = _sources(project, {'source': params['source']})
    measured = _acceleration(project[name])
    if not measured:
        raise refused(f'{name} has no acceleration channel to look for shocks in')
    asked = list(_dofs(params['dofs']) or measured)
    absent = [dof for dof in asked if dof not in measured]
    if absent:
        raise refused(f'no acceleration channel is at {", ".join(absent)}')
    with core_refusals():
        mask, said, out = _not_data(project, name, params['full_scale'])
        said += [f'{dof} was left out by the screen and was not searched: {why}'
                 for dof, why in out.items() if dof in asked]
        kept = [dof for dof in asked if dof not in out]
        if not kept:
            raise refused(f'every channel of {name} asked for was left out by its screen')
        found = se.propose_events(project[name], mask, dofs=kept,
                                  **_as_found(name),
                                  **{each.name: params[each.name] or None for each in STATED},
                                  **{each.name: params[each.name] for each in FOUND_BY
                                     if each not in STATED})
    return found, said


#: what a run that only proposed says of itself
NOT_MARKED = (f'Not marked: these are proposed and no copy was made. To mark them, choose under '
              f'"{ACCEPT.label}" and run it again')


def _taken(params: Mapping[str, Any], events: Sequence[se.ProposedEvent]) -> list[int]:
    """The events to mark, by number from one."""
    if params['accept'] != 'listed':
        if params['events'].strip():
            raise refused('events are listed and Mark does not say to use them; pick The events '
                          'listed, or clear the list', detail=of_param('accept'))
        return ([k for k, each in enumerate(events, 1) if not _held_back(each)]
                if params['accept'] == 'clear' else [])
    try:
        numbers = sorted({int(each) for each in params['events'].replace(',', ' ').split()})
    except ValueError:
        raise bad_request('the events are numbers, "1, 3"') from None
    if not numbers:
        raise refused('list the events to mark, by number')
    beyond = [str(each) for each in numbers if not 1 <= each <= len(events)]
    if beyond:
        raise refused(f'there is no event {", ".join(beyond)}: {len(events)} '
                      f'{agreeing(len(events), "are")} proposed')
    return numbers


def propose_shocks(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.propose_shocks`: the transients of a long record, each with its start, end, peak,
    lead and why it was picked (`core.shock_environment.propose_events`). Nothing is marked until
    a person lists the events or the rule is picked; they are then marked on a copy, and the
    record stays as it was. The events not marked are findings of the step."""
    name = params['source']
    if (params['accept'] == 'listed' and acting.agent() is not None
            and being_replayed() is None):
        raise refused('which events are shocks is a person\'s to say; an agent marks them by the '
                      'rule (accept: clear) or proposes them. Tell the person: the events you propose, '
                      'and that they list them with Propose Shocks', 'person_only')
    params, chosen, kept = _found_before(project, params)
    looked = _look(project, name, params, kept)
    if params['accept'] and not looked.taken:
        raise refused(looked.none_marked(), detail=of_param('accept', 'events'))
    if looked.taken and not looked.new:
        raise refused(looked.none_new(), detail=of_param('source'))
    added, instead = '', []
    if looked.taken:
        with step_of(project, PROPOSE, params, 'screen', {'source': [name]}) as step:
            step.chosen = chosen
            added, instead = _mark(project, step, looked, params['derivation'])
            step.note = '. '.join([
                looked.counted() + ('by the rule: every one nothing is said against'
                                    if params['accept'] == 'clear' else 'as listed'),
                *instead, *kept, *looked.before, *looked.marked()])
            step.presets.append(own_preset('Finding shocks', {
                each.name: params[each.name] for each in FOUND_BY}))
    return _proposed_views(name, project[name], looked.found, looked.new, looked.held,
                           [*instead, *looked.notes], added)


@dataclass(frozen=True)
class _Looked:
    """What the rule found in one record and which of it is to be marked, by number from one."""

    name: str
    found: se.ProposedEvents
    taken: list[int]
    #: the windows marked on the record before, and {event: window} of the events in them
    windows: list[Any]
    held: dict[int, int]
    before: list[str]
    notes: list[str]

    @property
    def new(self) -> list[int]:
        return [k for k in self.taken if k not in self.held]

    def none_marked(self) -> str:
        found = self.found
        return 'no event is marked: ' + (
            f'something is said against every one proposed: {", ".join(_left_for(found.events))}. '
            'List the ones to mark, by number, in Propose Shocks'
            if found.events else '. '.join([found.notes[0], *(each.effect for each in found.findings),
                                            *self.too_short()]))

    def too_short(self) -> list[str]:
        """What rose and was passed over for its length, and the field that lets it through."""
        short = [each for each in self.found.passed if 'under the least duration' in each]
        return [*short[:3], (f'Lower "{SHORTEST.label}" where one of these is the shock: a pulse of '
                             '1 ms is a drop\'s, and may be a lone wrong sample too')] if short else []

    def none_new(self) -> str:
        return (f'nothing to mark: every one of them is in a window already marked on '
                f'{self.name}')

    def counted(self) -> str:
        return (f'{len(self.new)} of {count_of(len(self.found.events), "event")} proposed '
                f'{agreeing(len(self.new), "are")} marked, ')

    def marked(self) -> list[str]:
        """Each event marked and why, how the background was read, and what was asked for."""
        return [*(f'Event {k} at {each.start:.4f} s from the record\'s start, in {self.name}: {each.why}'
                  for k, each in enumerate(self.found.events, 1) if k in self.new),
                *self.found.readings,
                *(note for note in self.found.notes if 'asked for' in note)]


def _look(project: Any, name: str, params: Mapping[str, Any], kept: Sequence[str] = ()
          ) -> _Looked:
    """The events of one record by the rule, and those `params` say to mark."""
    found, said = _proposals(project, {**params, 'source': name})
    taken = _taken(params, found.events)
    # a step from before the estimator was named marked its events in place of these
    older = _as_found(name).get('estimator') == se.QUIETEST_TENTH
    windows = _windows(project, name) if project[name].shocks and not older else []
    held = _in_windows(windows, found.events)
    before = [(f'{count_of(len(windows), "window", verb="were")} already marked on {name} and are '
               f'kept, ahead of the '
               'ones added')] if windows else []
    before += [f'Event {k} at {found.events[k - 1].start:.4f} s is in window {at} already marked '
               f'on {name}, and is not marked again' for k, at in held.items()]
    return _Looked(name, found, taken, windows, held, before,
                   [*kept, *said, *found.notes, *before])


def _marked_before(project: Any, derivation: str, name: str) -> tuple[int, str] | None:
    """The step of a derivation, from 0, that marked this record last, and its marked copy."""
    if not derivation:
        return None
    steps = project[derivation].steps
    of = _screened_of(steps)
    return next(((k, copied) for k, _read, record, copied in reversed(marks_of(steps))
                 if record == of.get(name, name)), None)


def _mark(project: Any, step: Any, looked: _Looked, derivation: str) -> tuple[str, list[str]]:
    """The new windows on a copy of the record, with what a run again needs and the findings: the
    copy's name, and what to say of the marks it replaces. A record has one set of marks in a
    derivation, so the copy takes the place of the one the last step to mark it made, whichever
    operation that was. With no new window there is no copy, and what was found is still kept."""
    name, found, added, instead = looked.name, looked.found, '', []
    if looked.new:
        made = copy.deepcopy(project[name])
        made.shocks = (*looked.windows, *(found.events[k - 1].shock for k in looked.new))
        called, replaying = f'{name} with shocks', being_replayed()
        last = _marked_before(project, derivation, name)
        held: Collection[str] = ()
        if replaying is not None:
            # as the step recorded it, over the marks an earlier step of the replay made
            called = next((copied for k, read, _record, copied in marks_of(replaying.record.steps)
                           if k == replaying.step and read == name), called)
            held = [called]
        elif last is not None:
            number, called = last
            if number != step.again:
                instead = [f'Replaces the marks of step {number + 1} on {name}']
            held = replaceable(project, derivation, [{'name': called}], [name])
        with in_place_of(project, held):
            added = project._derive(name, made, called)
        step.produced.append(added)
        step.of[added] = [name]
    step.quality.append({'record': name,
                         'notes': [*found.readings, *looked.notes, *found.passed],
                         'window_used': found.window,
                         'estimator': se.CLOSEST_QUARTER,
                         'backgrounds': found.backgrounds})
    put_findings(step, name, [*(replace(f, record_name=name) for f in found.findings),
                              *_of_events(name, found.events, looked.new, looked.held)])
    return added, instead


def _found_before(project: Any, params: Resolved
                  ) -> tuple[Resolved, dict[str, Any], list[str]]:
    """The params with what a person stated when the derivation last marked events of the record
    (`_as_before`). Which events they marked is kept from an agent's run only: a person's own run
    says it anew. The numbers a person listed are of the events their sizes found in the record as
    it was, so all of those sizes come with them, and a record that has changed is refused."""
    agent = acting.agent()
    marks = (ACCEPT, LISTED) if agent is not None and params['accept'] else ()
    params, chosen, kept = _as_before(project, PROPOSE, params,
                                      (*FIND[1:], *marks))
    if 'accept' not in chosen or params['accept'] != 'listed':
        return params, chosen, kept
    number, step = _last_of(project, PROPOSE, params['derivation'],
                            {params['source']})
    if content_hash(project[params['source']]) != next(
            entry['sha256'] for entry in step['reads'] if entry['name'] == params['source']):
        raise refused(f'{params["source"]} has changed since a person listed its events in step '
                      f'{number}, so the numbers may be of other events; a person lists them '
                      'again. Tell the person: that the record changed, and that they list its '
                      'events with Propose Shocks', 'person_only')
    names = [each.name for each in (*FIND[1:], *marks)]
    return (params.with_values({**params, **{each: step['params'][each] for each in names}}),
            {**chosen, **{each: step['chosen'][each] for each in names}}, kept)


def _in_windows(windows: Sequence[Any], events: Sequence[se.ProposedEvent]) -> dict[int, int]:
    """{event: window} of the events, by number from one, that a window already marked holds some
    of."""
    return {k: next(at for at, each in enumerate(windows, 1)
                    if each.start < event.stop and each.stop > event.start)
            for k, event in enumerate(events, 1)
            if any(each.start < event.stop and each.stop > event.start for each in windows)}


def _of_events(name: str, events: Sequence[se.ProposedEvent], taken: Sequence[int],
               held: Mapping[int, int]) -> list[SpecifyFinding]:
    """The findings of a step that marked events: what is said against each one marked by it or
    before (`held`), and each one that is not marked."""
    out = []
    for k, each in enumerate(events, 1):
        title = f'{name} proposed event {k}'
        if k in taken or k in held:
            out += [replace(f, record_name=title) for f in each.against]
        else:
            against = _said_against(each)
            out.append(SpecifyFinding.of(
                'event_not_marked', record_name=title, channel_name=each.channel,
                times=((each.start, each.stop),), measured=each.peak, unit='m/s²',
                measure='at its peak', facts={'against': [
                    [f.kind, f.measured, f.limit] for f in each.against]},
                effect='It is not in the shock specification'
                + (f'. Said against it: {against}.' if against else '.')))
    return out


#: an event no longer than this, in seconds, that takes up most of its record is one the record was
#: cut to, as a triggered one is; a longer one may be a change of level. This project's own
CUT_TO_SHOCK = 0.1


def _held_back(event: se.ProposedEvent) -> list[SpecifyFinding]:
    """What the rule leaves an event for: not that its record was cut to it."""
    return [each for each in event.against if each.kind != 'event_fills'
            or event.stop - event.start > CUT_TO_SHOCK]


def _left_for(events: Sequence[se.ProposedEvent]) -> list[str]:
    """'event 2 (event touches samples that are not data)' of each the rule leaves to a person."""
    return [f'event {k} ({_said_against(each)})' for k, each in enumerate(events, 1)
            if _held_back(each)]


def _said_against(event: se.ProposedEvent) -> str:
    return ', '.join(dict.fromkeys(f.title.lower() for f in event.against))


def _proposed_views(name: str, history: Any, found: se.ProposedEvents, taken: Sequence[int],
                    held: Mapping[int, int], notes: Sequence[str], added: str) -> list[dict]:
    begins = float(history.abscissa[0])
    with core_refusals():
        shown = samples_of(history)
    # what the screen masked is a gap in the plot, as it was in the search
    waveform = _waveforms(name, shown.history)
    masked = shown.said(name)
    notes = [*notes, *([f'{masked}, and none of it was searched'] if masked else [])]
    waveform['regions'] = [
        v.region(begins + each.shock.start, begins + each.shock.stop, 'segment',
                 f'Event {k}' + (', marked' if k in taken else ', marked before' if k in held else '')
                 + (', look at it' if _held_back(each) else ''))
        for k, each in enumerate(found.events, 1)]
    unit = unit_text('acceleration')
    views = [waveform]
    since = "s from the record's start"
    # the plot has the record's own times
    on_plot = ('Starts on the plot at [s]',) if begins else ()
    if found.events:
        views.append(v.table('Events proposed', (
            'Event', f'Start [{since}]', f'End [{since}]', *on_plot, 'Kept ahead [ms]', 'Kept after [ms]',
            f'Peak [{unit}]', f'Offset taken out of it [{unit}]', f'Peak at [{since}]', 'Channel', 'Seen on', 'Because', 'Against it',
            'State'), [
                [str(k), f'{each.start:.4f}', f'{each.stop:.4f}',
                 *(f'{begins + each.start:.4f}' for _ in on_plot), f'{1e3 * each.lead:.3g}',
                 f'{1e3 * each.tail:.3g}', f'{each.peak:.4g}', f'{each.offset:.4g}',
                 f'{each.peak_time:.4f}', each.channel, ', '.join(each.channels), each.why,
                 '. '.join(f.describe() for f in each.against) or 'Nothing',
                 'Marked' if k in taken else 'Marked before' if k in held else 'Proposed']
                for k, each in enumerate(found.events, 1)]))
    if found.passed:
        views.append(v.table('Passed over', ('What and why, times from the record\'s start',), [[each] for each in found.passed]))
    views.append(v.table('Background', (
        'Channel', f'Rms [{unit}]', 'Scatter [dB]', 'Threshold over it [dB]',
        f'Threshold, rms [{unit}]', 'Over again under [dB]', 'Record over it [%]', 'How'), [
            [dof, f'{each["rms"]:.4g}', f'{each["scatter_db"]:.2f}', f'{each["rise_db"]:.1f}',
             f'{each["threshold"]:.4g}', f'{each["release_db"]:.1f}',
             f'{100.0 * each["share_over"]:.3g}', said]
            for (dof, each), said in zip(found.backgrounds.items(), found.readings, strict=True)]))
    if found.findings:
        views.append(_findings('Said against the background', found.findings))
    clear = sum(not _held_back(each) for each in found.events)
    return [*views, v.reading('Shocks proposed', [
        v.row('Proposed', str(len(found.events)), None, 'pass' if found.events else 'warn'),
        v.row('With nothing said against them', f'{clear} of {len(found.events)}', None,
              'pass' if clear == len(found.events) else 'warn'),
        *(v.row(f'{f.channel_name}, {f.title}', f.effect, None, 'warn') for f in found.findings),
        v.row('Marked', f'{len(taken)}, on {added}' if added else NOT_MARKED if found.events
              else 'Not marked: there is nothing to mark', None, 'info' if added else 'warn')]),
        *_said(notes)]


def suggest_shock_events(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.suggest_shock_events`: the numbers of the events proposed that nothing is said
    against, and why the others are left. Nothing is marked."""
    if not params.get('source'):
        raise refused('pick the measured record first', detail=of_param('source'))
    form = {each.name: params.get(each.name, each.default) for each in FIND}
    try:
        form.update({each.name: float(form[each.name]) for each in (*FOUND_BY, FULL_SCALE)})
    except (TypeError, ValueError):
        raise bad_request('the sizes of the rule are numbers') from None
    found, _said_of = _proposals(project, form)
    clear = [str(k) for k, each in enumerate(found.events, 1) if not _held_back(each)]
    left = _left_for(found.events)
    reason = (f'{len(clear)} of {count_of(len(found.events), "event")} proposed '
              f'{agreeing(len(clear), "have")} nothing '
              'said against '
              'them.' if found.events else f'{found.notes[0]}.')
    if left:
        reason += f' Left for a person to decide: {", ".join(left)}.'
    return {'value': ', '.join(clear), 'reason': reason}


#: the requests that suggest a value for a field, answered with the value and the reason
SUGGESTIONS: dict[str, Callable[[Any, Mapping[str, Any]], dict[str, Any]]] = {
    'project.suggest_shock_events': suggest_shock_events,
}


def _last_of(project: Any, op_ids: str | Collection[str], derivation: str, names: set[str]
             ) -> tuple[int, dict[str, Any]] | None:
    """The last step of the derivation that ran the operation, or one of several, on any of
    these records, and its number."""
    op_ids = {op_ids} if isinstance(op_ids, str) else op_ids
    return next(((k, step) for k, step in reversed(list(enumerate(project[derivation].steps, 1)))
                 if step['operation'] in op_ids and not step.get('by_hand')
                 and names & {entry['name'] for entry in step['reads']}), None)


#: the operations that read the marked events, each by the same settings (`READ`): what a person
#: states of an event in one of them holds in the next
READING = ('project.screen_shocks', 'project.reduce_shocks', 'project.limit_shocks')
REPLICATE = 'project.replicate_shock'
#: where each operation takes what was stated of an event from: a replication reads one event of a
#: record by the range and the velocity change stated of it, in any of those or in its own last run
ALIKE = {**dict.fromkeys(READING, READING), REPLICATE: (*READING, REPLICATE)}


def _as_before(project: Any, op_id: str, params: Resolved, stated: Sequence[Param]
               ) -> tuple[Resolved, dict[str, Any], list[str]]:
    """The params with what a person stated and decided (`stated`) when the derivation last ran
    the operation on each of these records, who chose each of those, and a note of each. What was
    stated by record is put together; anything else stated differently is refused. A person
    changes one by sending it, or drops them all (`afresh`); an agent does neither.

    How the events are read is stated once: it is taken from the last of the operations that read
    them (`READING`), whichever it was. What a person sends is theirs and stands over what was
    kept, its default's own value included; a field the form filled in itself (`acting.preselected`)
    is not sent by anybody."""
    derivation, agent = params['derivation'], acting.agent()
    if not derivation or params.get('afresh'):
        if derivation and agent is not None:
            raise refused('running it afresh drops what a person stated and decided, and is a '
                          'person\'s alone; run it again without afresh, which keeps it. Tell the '
                          'person: what you would have dropped and why, and that they run it afresh',
                          'person_only')
        return params, {}, []
    names = [*_sources(project, params), *_tables(project, params)]
    def lasts(op_ids: str | Collection[str]) -> dict[int, tuple[Mapping[str, Any], list[str]]]:
        """The last run on each record, which has what was stated of it, whatever ran on another
        since."""
        out: dict[int, tuple[Mapping[str, Any], list[str]]] = {}
        for name in names:
            found = _last_of(project, op_ids, derivation, {name})
            if found is not None:
                out.setdefault(found[0], (found[1], []))[1].append(name)
        return out

    own = lasts(op_id)
    alike = FINDING if op_id in FINDING else ALIKE.get(op_id)
    reading = own if alike is None else lasts(alike)
    values, chosen, notes = {}, {}, []
    sent = params.given - acting.preselected()
    for param in stated:
        key, held = param.name, []
        last = reading if param in READ or op_id in FINDING else own
        for number, (step, of) in sorted(last.items()):
            who = step['chosen'].get(key)
            if who is not None and who['by'] == 'person':
                value = step['params'][key]
                held.append((number, value if param not in BY_RECORD else
                             _lines_about(value, of, [e['name'] for e in step['reads']]), who))
        if not held or (agent is None and EITHER.get(key) in sent and params[EITHER[key]]):
            continue
        said = '; '.join(dict.fromkeys(line for _k, value, _who in held
                                       for line in _worded(param, value).split('; '))) or 'blank'
        steps = (f'step{"s" * (len(held) != 1)} '
                 + ', '.join(str(number) for number, _value, _who in held))
        if agent is None and key in sent:
            if any(value not in ('', params[key]) for _k, value, _who in held):
                notes.append(f'"{param.label}" is {_worded(param, params[key])} now, in place of {said}, '
                             f'as a person stated it in {steps}')
            continue
        if param in BY_RECORD:
            merged = list(dict.fromkeys(line for _k, value, _who in held
                                        for line in _lines(value)))
            told = [line.rpartition(':')[0] for line in merged if ':' in line]
            apart = len(set(told)) != len(told)
            values[key] = '\n'.join(merged)
        else:
            apart = len({str(value) for _k, value, _who in held}) > 1
            values[key] = held[-1][1]
        if apart:
            raise refused(f'a person stated "{param.label}" differently for these records, in '
                          f'{steps}: {said}. A person says which holds for them together, or '
                          'they are read apart')
        chosen[key] = held[-1][2]
        typed_units.kept({key: held[-1][0]})
        if values[key] == params[key]:
            continue
        notes.append(f'Kept "{param.label}", {_one_line(values[key])}, as a person stated it in '
                     f'{steps}'
                     + (f'; agent {agent} asked for {params[key] or "blank"}'
                        if agent is not None and key in params.given else ''))
    return params.with_values({**params, **values}), chosen, notes


def _kept_view(notes: Sequence[str]) -> list[dict]:
    return [v.reading('Kept from Before', v.notes(notes, 'info'))] if notes else []


def screen_shocks(project: Any, params: Resolved) -> list[dict]:
    """`project.screen_shocks`: every fault of every event, with its size and what may be done.
    Nothing is changed and nothing is made; run in a derivation, the findings are recorded, and
    what a person stated the last time is kept (`_as_before`)."""
    params, chosen, kept = _as_before(project, 'project.screen_shocks', params, READ[2:])
    held = _reading(project, params)
    with step_of(project, 'project.screen_shocks', params, 'screen',
                 {'source': held['sources'][:1], 'more': held['sources'][1:]}) as step:
        step.chosen = chosen
        reads, notes = _events(project, held, params)
        step.quality, step.presets = _quality(reads, notes), _presets(held)
        rejected = [(each.event, dof) for each in reads for dof in each.event.rejected]
        total = sum(len(each.event.dofs) for each in reads)
        step.note = '. '.join([(f'{len(rejected)} of {count_of(total, "record")} '
                               f'{agreeing(len(rejected), "are")} rejected'), *kept])
    alike: dict[str, list[str]] = {}
    for event, dof in rejected:
        alike.setdefault(_titles(event, dof), []).append(se.at_dof(event.name, dof))
    return [_findings('Findings', (f for each in reads for f in each.event.findings)),
            _durations(reads),
            v.reading('Validity', [
                v.row('Rejected', f'{len(rejected)} of {count_of(total, "record")}', None,
                      'warn' if rejected else 'pass'),
                *(v.row(of[0], titles, None, 'warn') if len(of) == 1 else
                  v.row(count_of(len(of), 'record'), f'{titles}: {_few(of)}', None, 'warn')
                  for titles, of in alike.items())]), *_kept_view(kept),
            *_said(notes, held['sources'])]


SALVAGE = Param('salvage', 'Fill short gaps in', 'string', default='', multiline=True)
MOST_MISSING = Param('most_missing', 'Missing in all, at most', 'number',
                     default=100.0 * se.MISSING_SHARE, unit='%', min=0.1, max=50.0, step=1.0)
HIGH_PASS = Param('high_pass', 'High-pass at (0: none)', 'number', default=0.0, unit='Hz',
                  min=0.0, step=0.1)
HIGHEST = Param('highest', 'Highest SRS frequency (0: a tenth of the sample rate)', 'number',
                default=0.0, unit='Hz', min=0.0, step=100.0)


def _named_records(text: str, known: Mapping[str, Sequence[str]], asked: str
                   ) -> list[tuple[str, str]]:
    """The (event, DOF) records named on lines of the param `asked`, 'Flight event 1, 1Z+', or
    every one of an event named alone."""
    out = []
    for line in _lines(text):
        if line in known:
            out += [(line, dof) for dof in known[line]]
            continue
        event, _comma, dof = (piece.strip() for piece in line.rpartition(','))
        if event not in known or dof not in known[event]:
            raise refused(f'there is no record {line!r}; name one as "event, channel": '
                          + ', '.join(f'"{se.at_dof(name, dofs[0])}"' for name, dofs in known.items()),
                          detail=of_param(asked))
        out.append((event, dof))
    return list(dict.fromkeys(out))


def condition_shocks(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.condition_shocks`: a copy of a record with short gaps filled by the rule of
    `core.shock_environment.salvage`, high-passed no higher than its ceiling, or both. The
    record itself stays as it was."""
    from hertzforge.core.data import TimeHistory
    from hertzforge.core.screening import check_fill, finite_mask, high_pass
    from hertzforge.core.time_mask import runs_of

    name = params['source']
    corner = params['high_pass']
    if not params['salvage'].strip() and corner <= 0.0:
        raise refused('name a gap to fill or a corner to high-pass at',
                      detail=of_param('high_pass', 'salvage'))
    windows = _windows(project, name)
    with step_of(project, 'project.condition_shocks', params, 'screen',
                 {'source': [name]}) as step, core_refusals():
        named = _named_records(params['salvage'], {
            f'{name} event {k}': _acceleration(project[name])
            for k in range(1, len(windows) + 1)}, 'salvage')
        got, said = by_dof(project, name, [dof for _event, dof in named])
        made = got.history
        if masked := got.said(name):
            said.append(f'{masked}: what no gap filled is missing in the copy')
        step.note = '. '.join(said)
        rate = float(made.sample_rate)
        highest = params['highest'] or rate / 10.0
        dofs = _acceleration(made)
        repairs: list[dict[str, Any]] = []
        lines: dict[int, list[tuple[int, int]]] = {}
        for event, dof in named:
            window = windows[int(event.rpartition(' ')[2]) - 1]
            first, last = window.bounds(rate)
            i = [str(each) for each in made.response_dof].index(dof)
            lost = ~np.isfinite(made.ordinate[i, first:last])
            missing = int(lost.sum())
            lines.setdefault(i, []).extend((first + r.first, first + r.stop) for r in runs_of(lost))
            made, _held = se.salvage(made, window, dof, None, pyroshock=params['pyroshock'],
                                     most_missing=params['most_missing'] / 100.0)
            repairs.append({'kind': 'interpolate', 'channel': dof, 'event': event,
                            'samples': missing, 'share': missing / (last - first)})
        # a shock has no frame without its gap to hold the filled one against
        lined = [found for i, runs in lines.items() if (found := check_fill(
            made, finite_mask(made, None), i, runs, name=name, frames=False)) is not None]
        ceiling = se.highest_high_pass(highest)
        if corner > 0.0:
            shifted = [f'{dof} in event {k}' for k, window in enumerate(windows, 1)
                       for dof in dict.fromkeys(
                           f.channel_name for f in se.check_event(
                               made, window, per_octave=6, pyroshock=params['pyroshock'])
                           if f.kind == 'zero_shift')]
            if shifted:
                raise refused(f'{", ".join(shifted)} has a zero shift, which a high-pass hides '
                              'and does not correct; leave it out')
            data = np.array(np.real(made.ordinate), dtype=float)
            fields = made.record_fields()
            for i, dim in enumerate(made.ordinate_dim):
                if dim != 'acceleration':
                    continue
                # the ceiling holds for any shock, so it is asked for as a pyroshock's is
                done = high_pass(data[i], rate, corner=corner, pyroshock=True, highest=highest)
                data[i] = done.values
                fields['comment'][i] = f'{fields["comment"][i]} high-pass at {hertz(corner)}'.strip()
                repairs.append({'kind': 'high_pass', 'channel': str(made.response_dof[i]),
                                'samples': int(done.valid.sum()), 'corner': corner,
                                'ceiling': ceiling})
            before, made = made, TimeHistory(made.abscissa, data, **fields)
            made.source, made.shocks = before.source, before.shocks
        added = project._derive(name, made, after(name, 'conditioned'))
        step.produced.append(added)
        step.quality = [{'record': name, 'channels': dofs, 'repairs': repairs,
                         **({'findings': [each.as_dict() for each in lined]} if lined else {})}]
    rows = [[each['channel'], 'Gap filled with a straight line' if each['kind'] == 'interpolate'
             else f'High-pass at {hertz(each["corner"])}, ceiling {hertz(each["ceiling"])}',
             each.get('event', 'The whole record'), str(each['samples']),
             f'{100 * each["share"]:.3g} %' if 'share' in each else ''] for each in repairs]
    return [_waveforms(added, project[added]),
            v.table(f'Changed in {added}', ('Channel', 'Change', 'Where', 'Samples',
                                            'Share of the event'), rows),
            *([v.table('Found while repairing', ('Finding', 'What can be done'), [
                (each.describe(), as_one(ways_out(each))) for each in lined])] if lined else []),
            v.reading('Conditioned', [v.row('Added', added, None, 'info'),
                                      *(v.row('Screened', each, None, 'info') for each in said)])]


def _waveforms(name: str, history: Any) -> dict[str, Any]:
    t = np.asarray(history.abscissa, dtype=float)
    lines = []
    for i, dim in enumerate(history.ordinate_dim):
        row = np.real(history.ordinate[i])
        good = np.isfinite(row)
        if dim == 'acceleration' and good.any():
            lines.append(v.series(str(history.response_dof[i]), 'measured',
                                  *_trace(t[good], row[good])))
    return v.spectrum(name, TIME, v.axis('Acceleration', unit_text('acceleration'), 'linear'),
                      lines, link='time')


def suggest_shock_settings(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.suggest_shock_settings`: what the records themselves suggest, each with why.
    Nothing is applied."""
    held = _reading(project, {**params, 'per_octave': '12'})
    reads, notes = _events(project, held, params)
    settings = reads[0].event.settings if reads else {}
    if not reads:
        raise refused('no event was read')
    low, high = settings['low'], settings['high']
    corner = se.highest_high_pass(high)
    rows = [['Frequency grid', '1/12 octave',
             (f'The finer of the two in use, and what {GRIDS[12]} asks for; 1/6 octave is enough '
             f'for {GRIDS[6]}')],
            ['From', hertz(low), ('One over the shortest event, and at least 1 Hz: a lower '
             'line has less than one period in the window')],
            ['To', hertz(high), ('A tenth of the lowest sample rate: over it the peaks fall '
             'between samples')],
            ['High-pass, at most', f'{hertz(corner)}',
             (f'20 Hz or 0.1 % of {hertz(high)}, whichever is lower: a higher corner can hide a '
             'zero shift. Use one only for drift; it does not correct a zero shift')]]
    for each in reads:
        event = each.event
        for dof in event.dofs:
            kinds = {f.kind for f in event.findings if f.channel_name == dof}
            if dof in event.rejected:
                fill = any(f.kind == 'gap_in_pulse' and 'interpolate' in f.actions
                           for f in event.findings if f.channel_name == dof)
                rows.append(['Fill the gap, or leave out' if fill else 'Leave out',
                             se.at_dof(event.name, dof), _titles(event, dof)])
            elif kinds & {'near_range', 'polarity', 'no_noise_reference'}:
                rows.append(['Look at', se.at_dof(event.name, dof), _titles(event, dof, False)])
    return [v.table('Suggested', ('Setting', 'Suggested', 'Because'), _in_one(rows, 1)),
            *_said(notes, held['sources'])]


# ---- reduce --------------------------------------------------------------------------------


def _way_out(reads: Sequence[Read]) -> str:
    """What answers each kind of rejection where every record is rejected: the velocity the event
    had, stated or accepted, and any other fault accepted by name or its record left as it is at
    the limit."""
    found = [f for each in reads for f in each.event.findings
             if f.default_action == 'reject_channel']
    out = ''
    if any(f.kind == 'net_velocity' for f in found):
        out += ('. Where the event had a velocity change of its own, as a drop has, state it under '
                f'"{KNOWN_CHANGE.called}", or accept each finding of it by name')
    if others := list(dict.fromkeys(f.title for f in found if f.kind != 'net_velocity'
                                    and _may_be_right(f))):
        out += (f'. Where a record is right as it is, accept its {" and ".join(others)} finding, '
                'and it is used from then on')
    return out


SIGNED = Param('signed', 'Positive and negative spectra too', 'boolean', default=False)


def reduce_shocks(project: Any, params: Resolved) -> list[dict]:
    """`project.reduce_shocks`: the maximax SRS of every valid event and channel, an SRS set per
    record, with the effective durations. A rejected one is drawn and is not in the set, so
    nothing that reads the set later uses it unseen. How the events are read is kept from the
    step before (`_as_before`)."""
    from hertzforge.core.data import Srs

    params, chosen, kept = _as_before(project, 'project.reduce_shocks', params, READ[2:])
    held = _reading(project, params)
    with step_of(project, 'project.reduce_shocks', params, 'reduce',
                 {'source': held['sources'][:1], 'more': held['sources'][1:]}) as step:
        step.chosen = chosen
        reads, notes = _events(project, held, params)
        added: list[str] = []
        signed: list[str] = []
        for name in dict.fromkeys(each.source for each in reads):
            rows, dofs, units, comments, blocks = [], [], [], [], []
            for event in (each.event for each in reads if each.source == name):
                srs = event.spectra['maximax']
                for i, dof in enumerate(event.dofs):
                    if dof in event.rejected or not np.isfinite(srs.ordinate[i]).all():
                        notes.append(f'{event.name}, {dof} is not in the set: '
                                     f'{_titles(event, dof) or "no spectrum"}')
                        continue
                    good = srs.abscissa[event.valid[i]]
                    rows.append(srs.ordinate[i])
                    dofs.append(dof)
                    units.append(srs.ordinate_unit[i])
                    comments.append(srs.comment[i] + (
                        '' if good.size == srs.abscissa.size else
                        f'; {good.size} of {count_of(srs.abscissa.size, "line")} '
                        f'{agreeing(good.size, "stand")} over the noise'
                        + (f', from {hertz(good[0], good[-1])}' if good.size else '')))
                    blocks.append(event.name)
            if not rows:
                continue
            made = Srs(srs.abscissa, np.asarray(rows), response_dof=dofs,
                       ordinate_dim=['acceleration'] * len(rows), ordinate_unit=units,
                       comment=comments, block=blocks, q=held['q'], kind='maximax')
            for kind in ('positive', 'negative') if params['signed'] else ():
                one_way = Srs(srs.abscissa, np.asarray([
                    event.spectra[kind].ordinate[event.dofs.index(dof)]
                    for event in (each.event for each in reads if each.source == name)
                    for dof in event.dofs if (event.name, dof) in zip(blocks, dofs, strict=True)]),
                    response_dof=dofs, ordinate_dim=['acceleration'] * len(rows),
                    ordinate_unit=units, comment=[each.replace('maximax', kind) for each in comments],
                    block=blocks, q=held['q'], kind=kind)
                signed.append(project._derive(name, one_way, _called(name, f'{kind} shock SRS')))
                step.of[signed[-1]] = [name]
            added.append(project._derive(name, made, _called(name, 'shock SRS')))
            step.of[added[-1]] = [name]
        if not added:
            raise refused('every record is rejected: '
                          + '; '.join(note for note in notes if 'is not in the set' in note)
                          + _way_out(reads), detail=of_param(KNOWN_CHANGE.name) if any(
                              f.kind == 'net_velocity' for each in reads
                              for f in each.event.findings) else None)
        # the maximax last: it is what the next step is given
        step.produced += [*signed, *added]
        step.quality, step.presets = _quality(reads, notes), _presets(held)
        step.note = '. '.join(kept)
    settings = reads[0].event.settings
    return [v.spectrum('Maximax SRS of every record', FREQUENCY, LEVEL,
                       _curves([each.event for each in reads]), link='frequency'),
            *(v.spectrum(f'{kind.capitalize()} SRS of every record', FREQUENCY, LEVEL,
                         _curves([each.event for each in reads], kind=kind), link='frequency')
              for kind in ('positive', 'negative') if signed),
            _durations(reads),
            v.reading('Shock SRS', [
                *([v.row('Added beside it', _few(signed), None, 'info')] if signed else []),
                v.row('Added', added[0] if len(added) == 1 else
                      f'{count_of(len(added), "record")}: {_few(added)}', None, 'info'),
                v.row('Q', float(held['q']), '', 'info'),
                v.row('Grid', f'1/{held["per_octave"]} octave', None, 'info'),
                v.row('From', float(settings['low']), 'Hz', 'info'),
                v.row('To', float(settings['high']), 'Hz', 'info')]), *_kept_view(kept),
            *_said(notes, held['sources'])]


# ---- combine -------------------------------------------------------------------------------


def _statistic(params: Mapping[str, Any]) -> dict[str, Any]:
    """The statistic and only the settings it reads."""
    name = params['statistic']
    out: dict[str, Any] = {'statistic': name, 'coverage': params['coverage']}
    if name in ('tolerance', 'distribution_free'):
        out['confidence'] = params['confidence']
    if name == 'mean_k':
        out['k'] = params['k']
    if name in ('tolerance', 'mean_k') and params['sigma_db'] > 0.0:
        out['sigma_db'] = params['sigma_db']
    return out


def _limits(project: Any, held: Mapping[str, Any]
            ) -> tuple[dict[str, se.ShockLimit], list[Read], list[str]]:
    """What a recipe gives now: its limit over every channel, at '', or the limit of each channel
    at its DOF, all over one band; the events they are over; and what to say of it. The records
    left out and restored are held by record, event and channel, which a rename leaves alone."""
    reads, notes = _events(project, held)
    order = _order(held)
    names = {(order.index(each.source), each.number): each.event.name for each in reads}
    pairs = {key: [(names[record, number], dof) for record, number, dof in held[key]]
             for key in ('reject', 'restore')}
    who = held['accepted']
    measured = {each.event.name for each in reads if each.event.shock is not None}

    def over(dof: str, band: Sequence[float] | None) -> se.ShockLimit:
        own = {key: [each for each in said if dof in ('', each[1])] for key, said in pairs.items()}
        with core_refusals():
            limit = se.limit_across(
                [each.event for each in reads], **held['statistic'], **own,
                acceptance=(None if who is None or not own['restore']
                            else Acceptance(who['by'], who['reason'])),
                floor=held['floor'] or None, band=None if band is None else tuple(band),
                dofs=[dof] if dof else None,
                **{key: {each.event.name: held[key][order.index(each.source)] for each in reads}
                   for key in ('weight', 'adder_db') if held.get(key)})
        if not any(name in measured for name, _dof in limit.used):
            raise refused('every measured record was left out, so only the table is left: use it '
                          'as the specification it is, or restore a record')
        return limit

    if not held.get('each'):
        limits = {'': over('', held['band'])}
    else:
        dofs = list(dict.fromkeys(dof for each in reads for dof in each.event.dofs))
        if len(dofs) < 2:
            raise refused(f'the records have one channel, {dofs[0]}: take one limit over it')
        limits = {}
        for dof in dofs:
            try:
                limits[dof] = over(dof, held['band'])
            except ProtocolError as error:
                raise refused(f'{dof} has no limit of its own: {error}. Name the other channels '
                              f'under "{DOFS.label}", or take one limit over them',
                              detail=of_param('dofs')) from error
        ends = {limit.band for limit in limits.values()}
        if len(ends) > 1:
            # one test, one band: the one every channel is valid in
            band = (max(low for low, _high in ends), min(high for _low, high in ends))
            if not band[0] < band[1]:
                raise refused('the channels share no band in which all of them are valid')
            notes.append(f'every channel is held to {hertz(*band)}, the band all of '
                         'them are valid in')
            limits = {dof: over(dof, band) for dof in dofs}
    return limits, reads, notes + list(dict.fromkeys(
        note for limit in limits.values() for note in _titled(limit.notes)))


def _used(limits: Mapping[str, se.ShockLimit]) -> list[tuple[str, str]]:
    return [each for limit in limits.values() for each in limit.used]


def _pooled(limits: Mapping[str, se.ShockLimit]) -> dict[str, int]:
    """The channels one limit was taken over and the records of each, where there are several:
    each control of a test written from it is asked for the most any of them saw."""
    dofs = [dof for _event, dof in _used(limits)]
    count = {dof: dofs.count(dof) for dof in sorted(set(dofs))}
    return count if '' in limits and len(count) > 1 else {}


def _channels_row(limits: Mapping[str, se.ShockLimit]) -> dict[str, Any]:
    if '' not in limits:
        return v.row('Channels', f'A limit for each: {", ".join(limits)}', None, 'info')
    dofs = sorted({dof for _event, dof in _used(limits)})
    named = [dof for dof in dofs if dof]
    return v.row('Channels', (f'{", ".join(named)} taken as one limit' if len(named) > 1 else
                              ''.join(named) or 'Not named') + (
        ', with a table that names no channel' if named and '' in dofs else ''), None, 'info')


def _order(held: Mapping[str, Any]) -> list[str]:
    """The records and tables of a recipe, in the order its left-out records count them."""
    return [*held['sources'], *held.get('tables', ())]


def _restoring(project: Any, params: Mapping[str, Any], reads: Sequence[Read],
               records: Sequence[tuple[str, str]]) -> dict[str, str] | None:
    """Who accepted that each of these rejected records is used, each accepted by its own name;
    a refusal naming those nobody did."""
    if not records:
        return None
    by_name = {each.event.name: each for each in reads}
    found, waiting = [], []
    for name, dof in records:
        each = by_name[name]
        if dof not in each.event.rejected:
            raise refused(f'{name}, {dof} is not rejected, so there is nothing to restore',
                          detail=of_param(RESTORE.name))
        condition = _use_although(project, each, dof)
        who = _accepted(project, params, condition)
        if who is None:
            waiting.append(condition)
        else:
            found.append((se.at_dof(name, dof), who))
    if waiting:
        raise _asked('A record that a finding rejects is used only when a person accepts it',
                     waiting, RESTORE.name)
    if len(found) == 1:
        return {'by': found[0][1].by, 'reason': found[0][1].reason}
    return {'by': ', '.join(dict.fromkeys(who.by for _record, who in found)),
            'reason': '; '.join(f'{record}: {who.reason}' for record, who in found
                                if who.reason)}


#: what a person states and decides of a shock limit, beside how the events are read
LIMITED_BY = (STATISTIC, COVERAGE, CONFIDENCE, K, SIGMA, FLOOR, REJECT, RESTORE, BAND_LOW,
              BAND_HIGH, WEIGHTS, ADDERS)


#: those of them with a line to each record
BY_RECORD = (REJECT, RESTORE, WEIGHTS, ADDERS)


def _in_stated_band(project: Any, params: Resolved) -> tuple[Resolved, list[str]]:
    """The params with the events read over the band stated at Screen, where no band is typed and
    the events hold more, and what to say of it."""
    held = _reading(project, params)
    low, high = _read_over(project, held)
    stated = stated_band.lowest_stated(project, params['derivation'])
    top, notes = stated_band.highest_stated(project, params['derivation']), []
    if stated is not None and not params['low'] and low < stated[0] < high:
        params = params.unsent('low', stated[0])
        notes.append(stated_band.taken_from(stated))
        low = stated[0]
    if not params['high'] and low < top < high:
        params = params.unsent('high', top)
        notes.append(f'Taken to {hertz(top)}, the highest frequency of a shock stated at Screen. '
                     'Type a higher one to have the lines over it')
    return params, notes


def limit_shocks(project: Any, params: Resolved) -> list[dict]:
    """`project.limit_shocks`: the limit over every event and channel by a named statistic, held
    to a floor when one is asked for (`core.shock_environment.limit_across`). Run again in a
    derivation, it keeps what a person stated and decided (`_as_before`)."""
    from hertzforge.core.data import Srs

    params, chosen, kept = _as_before(project, 'project.limit_shocks', params,
                                      (*READ[2:], *LIMITED_BY))
    params, from_stated = _in_stated_band(project, params)
    held = _reading(project, params)
    sources, order = held['sources'], _order(held)
    alone: list[str] = []
    if not held['tables']:
        params, alone = one_alone(params, sum(
            len(_windows(project, name)) * (1 if params['limits'] == 'each' else len(
                held['dofs'] or _acceleration(project[name]))) for name in dict.fromkeys(sources)))
    both_ends(params, BAND_LOW, BAND_HIGH)
    in_order(params['band_low'], params['band_high'], BAND_LOW.called,
             BAND_HIGH.called)
    terms = source_terms(project, params, order,
                         params['statistic'] in ('envelope', 'distribution_free'))
    terms.notes[:0] = alone
    params = terms.recorded(params)
    with step_of(project, 'project.limit_shocks', params, 'combine',
                 {'source': sources[:1], 'more': sources[1:],
                  'table': held['tables']}) as step:
        step.chosen = chosen
        # by record, in the order the recipe counts them, so what is made of the limit has them
        held |= {key: [said.get(name, usual) for name in order] for key, said, usual in (
            ('weight', terms.weight, 1.0), ('adder_db', terms.adder_db, 0.0)) if said}
        reads, _notes = _events(project, held, params)
        known = {each.event.name: each.event.dofs for each in reads}
        at = {each.event.name: (order.index(each.source), each.number) for each in reads}
        free = {(each.event.name, f.channel_name) for each in reads for f in each.event.findings
                if f.default_action == 'keep' and KINDS[f.kind][1] == 'reject_channel'
                and f.channel_name not in each.event.rejected}
        # one whose findings were accepted since is used without being named
        restore = [each for each in _named_records(params['restore'], known, 'restore')
                   if each not in free]
        if not restore and (rejected := [each for each in reads if each.event.rejected]) and all(
                set(each.event.dofs) <= set(each.event.rejected) for each in reads):
            raise refused('every record is rejected: ' + '; '.join(
                f'{se.at_dof(each.event.name, dof)}: {_titles(each.event, dof)}'
                for each in rejected for dof in each.event.rejected) + _way_out(reads)
                + f'. Or name it under "{RESTORE.label}"', detail=of_param(RESTORE.name))
        left = _named_records(params['reject'], known, 'reject')
        held |= {
            'statistic': _statistic(params), 'floor': params['floor'],
            'band': [params['band_low'], params['band_high']] if params['band_low'] else None,
            'reject': [[*at[name], dof] for name, dof in left],
            'restore': [[*at[name], dof] for name, dof in restore],
            'accepted': _restoring(project, params, reads, restore)}
        if params['limits'] == 'each':
            held['each'] = True
        limits, reads, notes = _limits(project, held)
        notes = [*from_stated, *notes]
        limit, used = next(iter(limits.values())), _used(limits)
        dofs = sorted({dof for _event, dof in used})
        made = Srs(limit.limit.frequencies, np.vstack([each.limit.levels
                                                       for each in limits.values()]),
                   response_dof=[dof or (dofs[0] if len(dofs) == 1 else '') for dof in limits],
                   ordinate_dim=['acceleration'] * len(limits),
                   ordinate_unit=[reads[0].event.spectra['maximax'].ordinate_unit[0]] * len(limits),
                   comment=[(f'{each.limit.describe()}, maximax SRS at Q={held["q"]:g}, '
                             f'1/{held["per_octave"]} octave'
                             + ''.join(f', with the table {table}' for table in held['tables']))
                            for each in limits.values()],
                   q=held['q'], kind='maximax')
        added = project._derive(sources[0], made, _called(sources[0], 'shock limit') if len(
            set(sources)) == 1 else of_several(project, sources, 'shock limit',
                                               params['derivation']),
                                recipe=('limit_shocks', held))
        step.produced.append(added)
        step.quality = _quality(reads, notes)
        for entry in step.quality:
            here = order.index(entry['record'])
            entry['used'] = [se.at_dof(name, dof) for name, dof in used if at[name][0] == here]
            entry['applied'] = applied(terms.weight.get(entry['record'], 1.0),
                                       terms.adder_db.get(entry['record'], 0.0))
            entry['restored'] = [se.at_dof(name, dof) for each in limits.values() for name, dof in each.restored
                                 if at[name][0] == here]
            # what settles the findings on each (`core.derivation.settled_in_use`)
            entry['left_out'] = [se.at_dof(name, dof) for name, dof in left
                                 if at[name][0] == here]
            entry['covers'] = [{'of': se.at_dof(each.event.name, dof),
                                'condition': _use_although(project, each, dof),
                                'titles': _held_against(each.event, dof)}
                               for each in reads if each.source == entry['record']
                               for name, dof in restore if name == each.event.name]
        step.quality[0]['channels_pooled'] = _pooled(limits)
        step.quality[0]['floor_governs'] = [list(band) for each in limits.values()
                                            for band in each.floor_governs] if len(
            limits) > 1 else limit.floor_governs
        step.presets = [*_presets(held), *term_presets(terms)]
        short = [] if params['floor'] else _under_floor(limits)
        if short:
            for each in limits.values():
                each.notes[:] = [note for note in each.notes if 'no floor was asked for' not in note]
        counted = _points_counted(limits, reads)
        found = [*terms.found, *_band_cut(held, limits, reads), *short, *counted, *(stated_for_many(order, min(
            each.limit.count for each in limits.values()), params['sigma_db'])
                                 if params['statistic'] == 'tolerance' else ()),
                 *stated_band.under_it(project, params['derivation'], order[0],
                                       limit.limit.frequencies, limit.limit.count,
                                       limit.limit.levels, 20.0)]
        put_findings(step, order[0], [
            replace(each, record_name=added) if each.kind in (
                'limit_band_cut', 'under_shock_floor', 'points_as_records')
            else each for each in found])
        if limit.floor is not None:
            step.quality[0]['over_mean_db'] = limit.floor.over_mean_db
            step.presets.append({'name': limit.floor.name, 'reference': limit.floor.reference,
                                 'sets': {'over_mean_db': limit.floor.over_mean_db}})
        idle = unused(next(op for op in OPERATIONS if op.id == 'project.limit_shocks'), params)
        step.note = '; '.join([*(f'{dof}: {said}' if dof else said for dof, said in (
            (dof, each.limit.describe()) for dof, each in limits.items())),
            *dict.fromkeys(note for each in limits.values() for note in _titled(each.notes)),
            *terms.notes, *kept, *idle])
    return [_limit_view(added, limits, reads), _limit_reading(added, limits, reads),
            _durations(reads), *_kept_view(kept),
            # what is found of the limit before what is noted of the records it is over
            *_said([*(each.describe() for each in found), *terms.notes, *idle, *notes],
                   [each.source for each in reads])]


def _band_cut(held: Mapping[str, Any], limits: Mapping[str, se.ShockLimit],
              reads: Sequence[Read]) -> list[SpecifyFinding]:
    """A finding where the limit covers less than the band a person asked for, with what has no
    levels to take one from at the ends it lost."""
    band, grid = held.get('band') or (None, None), 2.0 ** (2.0 / held['per_octave'])
    asked = band[0] or held['low'], band[1] or held['high']
    got = (max(each.band[0] for each in limits.values()),
           min(each.band[1] for each in limits.values()))
    # the grid and a table's own lines may each end up to a line short of what was asked
    lost = [span for span in ((asked[0], got[0]), (got[1], asked[1]))
            if span[0] and span[1] and span[1] > span[0] * grid]
    if not lost:
        return []
    used, why = _used(limits), []
    for each in reads:
        for i, dof in enumerate(each.event.dofs):
            if (each.event.name, dof) not in used:
                continue
            f = each.event.spectra['maximax'].abscissa
            good = f[each.event.valid[i]]
            ends = [good[0], good[-1]] if good.size else []
            if ends and any(np.isclose(end, at) for end, at in zip(ends, got, strict=True)
                            if any(at in span for span in lost)):
                table = each.source in held.get('tables', ())
                why.append(f'{each.source if table else se.at_dof(each.event.name, dof)} '
                           + ('has levels from ' if table else 'stands over its noise from ')
                           + hertz(*ends))
    return [SpecifyFinding.of(
        'limit_band_cut', bands=tuple(lost), facts={'why': list(dict.fromkeys(why))},
        effect=f'The limit runs from {hertz(*got)}, where every record in it has levels'
        + (f': {first_few(list(dict.fromkeys(why)), "records")}' if why else '')
        + '. Nothing is specified outside that. Leave out what is short, or give it levels there.')]


def _points_counted(limits: Mapping[str, se.ShockLimit], reads: Sequence[Read]
                    ) -> list[SpecifyFinding]:
    """A finding where one limit is over several points of the same records, each counted as a
    record: how many of each there are, and the factor for the records alone."""
    source = {each.event.name: each.source for each in reads}
    at = [(event, dof) for event, dof in _used(limits) if dof]      # a table names no point
    shocks, points = {event for event, _dof in at}, sorted({dof for _event, dof in at})
    if '' not in limits or len(points) < 2 or len(shocks) == len(at):
        return []
    limit = limits[''].limit
    count, known = limit.count, limit.sigma_db is not None
    # a record can hold several shocks, and each of those is a sample of its own
    noun = 'record' if len({source[each] for each in shocks}) == len(shocks) else 'shock'
    said = (f'The limit is over {count_of(count, "shock spectrum", "shock spectra")}, '
            + ('which' if count == len(at) else f'{len(at)} of which')
            + f' are {count_of(len(shocks), noun)} at {count_of(len(points), "point")}. The points '
            f'of one {noun} are not independent, so the limit rests on less than {count} records.')
    if limit.statistic == 'tolerance':
        alone = len(shocks) + count - len(at)
        said += f' It stands at k = {limit.factor:.4g}, for {count}. ' + (
            f'With one point of each, k for {alone} would be '
            f'{tolerance_factor(alone, limit.coverage, limit.confidence, sigma_known=known):.4g}.'
            if alone > 1 or known else 'One alone has no scatter to take a k from.')
    return [SpecifyFinding.of(
        'points_as_records', channel_name=', '.join(points), measured=count, unit='shock spectra',
        measure=f'of {count_of(len(shocks), noun)}',
        facts={'records': len(shocks), 'channels': points}, effect=said, details={'sheet': said})]


def _under_floor(limits: Mapping[str, se.ShockLimit]) -> list[SpecifyFinding]:
    """A finding where no floor was asked for and the limit is under the one a standard sets."""
    floor, out = se.SHOCK_FLOORS['SMC-S-016'], []
    for dof, each in limits.items():
        f, low = each.limit.frequencies, se.under_floor(each.limit, floor)
        if low.any():
            under = float(np.max(each.limit.mean_db + floor.over_mean_db - each.limit.levels_db))
            out.append(SpecifyFinding.of(
                'under_shock_floor', channel_name=dof, bands=((float(f[low][0]), float(f[low][-1])),),
                measured=under, unit='dB', measure='under it at most',
                facts={'lines': [int(low.sum()), int(f.size)]},
                effect=f'{floor.reference} accepts no less than {floor.over_mean_db:g} dB over the '
                f'log mean of the records, and {int(low.sum())} of {count_of(f.size, "line")} '
                f'{agreeing(int(low.sum()), "are")} under that. Where it applies, choose '
                f'{floor.name} under "{FLOOR.label}"'))
    return out


def _limit_view(name: str, limits: Mapping[str, se.ShockLimit], reads: Sequence[Read],
                also: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    used = _used(limits)
    lines = []
    for dof, limit in limits.items():
        of, f = f', {dof}' if dof else '', limit.limit.frequencies
        lines += [_positive(f'Envelope{of}', 'other', f, limit.envelope.levels),
                  _positive(f'Limit{of}', 'limit', f, limit.limit.levels)]
    # what was worked out is first, so that a long list of records does not hide it
    return v.spectrum(f'{name} over {count_of(len(used), "record")}', FREQUENCY, LEVEL, [
        *also, *reversed(lines), *_curves([each.event for each in reads], used)], link='frequency')


def _governs(limits: Mapping[str, se.ShockLimit]) -> list[dict[str, Any]]:
    rows = []
    for dof, limit in limits.items():
        of = f', {dof}' if dof else ''
        if limit.floor is None:
            return [v.row('Floor', 'None asked for', None, 'info')]
        said = ', '.join(hertz(a, b) for a, b in limit.floor_governs)
        rows.append(v.row(f'Floor of {limit.floor.name}{of}', f'governs {said}' if said else
                          'governs nowhere', None, 'info'))
    return rows


def _limit_reading(added: str, limits: Mapping[str, se.ShockLimit], reads: Sequence[Read]
                   ) -> dict[str, Any]:
    band = next(iter(limits.values())).band
    rows = [v.row('Added', added, None, 'info'), _channels_row(limits),
            *(v.row(f'Limit, {dof}' if dof else 'Limit', limit.limit.describe(), None, 'info')
              for dof, limit in limits.items()),
            v.row('From', band[0], 'Hz', 'info'), v.row('To', band[1], 'Hz', 'info'),
            *_governs(limits)]
    with core_refusals():
        took = se.data_duration([each.event for each in reads], _used(limits))
    rows += [v.row('Effective duration TE, the part near the peak, median', took['median'], 's',
                   'info'),
             v.row('Shortest', took['shortest'], 's', 'info'),
             v.row('Longest', took['longest'], 's', 'info')]
    return v.reading('Shock limit', rows)


# ---- shape and margin ----------------------------------------------------------------------


def _chain(project: Any, name: str) -> list[str]:
    """An object one of these operations made and everything its recipe reads, by name; the
    object alone for any other."""
    out, waiting = [], [name]
    while waiting:
        each = waiting.pop(0)
        if each in out:
            continue
        out.append(each)
        made = project.provenance.get(each) or {}
        if made.get('verb') in ('shape_shock', 'margin_shock'):
            waiting.append(made['source'])
        elif made.get('verb') == 'limit_shocks':
            waiting += _order(made['params'])
    return out


def _there(project: Any, name: str) -> list[str]:
    chain = _chain(project, name)
    gone = [each for each in chain if each not in project]
    if gone:
        several = len(gone) > 1
        named = f'{", ".join(gone[:-1])} and {gone[-1]}' if several else gone[0]
        raise refused(f'{name} rests on {named}, which {"are" if several else "is"} not in the '
                      f'project. Import {"each" if several else "it"} again under its name, or run '
                      'again the step that made it; or take another limit over records that are '
                      'here with Shock Limit')
    return chain


def _as_made(project: Any, name: str, frequencies: Any, levels: np.ndarray) -> None:
    """Refuse an object that is not what its recipe gives now: one edited since, or one whose
    records changed."""
    now = project[name]
    x, y = np.asarray(now.abscissa, dtype=float), np.real(now.ordinate)
    if x.shape != np.shape(frequencies) or y.shape != levels.shape or not (
            np.allclose(x, frequencies, rtol=1e-9, atol=0.0)
            and np.allclose(y, levels, rtol=1e-9, atol=0.0)):
        raise refused(f'{name} is not what its records and settings give now: it was edited, or '
                      'a record changed. Make it again')


def _limit_of(project: Any, name: str
              ) -> tuple[dict[str, se.ShockLimit], list[Read], list[str]]:
    made = project.provenance.get(name) or {}
    if made.get('verb') != 'limit_shocks':
        raise refused(f'{name} was not made by Shock Limit, so what it rests on is not known')
    _there(project, name)
    found = _limits(project, made['params'])
    limits = list(found[0].values())
    _as_made(project, name, limits[0].limit.frequencies,
             np.vstack([each.limit.levels for each in limits]))
    return found


@dataclass(frozen=True, eq=False)
class Shaped:
    """A specification worked out again: its shape at each control (at '' for one over every
    channel), the tolerance and the DOF it is written with, and the limits under it."""

    shapes: dict[str, se.ShapedShock]
    tolerance: str
    dof: str | None
    limits: dict[str, se.ShockLimit]
    reads: list[Read]
    recipe: dict[str, Any]
    #: the shocks to run on each axis, as `_count` has them; None where nobody said
    count: dict[str, Any] | None = None
    #: what is done where the tolerance widens with frequency (`WIDENING`)
    widening: str = 'keep'

    def held_to(self) -> se.ShockTolerance:
        """The tolerance chosen, or its tightest band over every frequency."""
        chosen = se.TOLERANCES[self.tolerance]
        return chosen.tightest() if self.widening == 'tightest' else chosen

    def specification(self) -> Any:
        """The shapes as one specification, a record for each control."""
        return se.at_controls([shape.specification(self.held_to(), dof or self.dof)
                               for dof, shape in self.shapes.items()])


def _count(params: Mapping[str, Any], before: dict[str, Any] | None = None
           ) -> dict[str, Any] | None:
    """The number of shocks a form states, or the one stated `before` where it states none."""
    if params['shocks']:
        return {'count': int(params['shocks']), 'directions': params['directions']}
    return before


def _to_run(count: Mapping[str, Any] | None) -> dict[str, Any]:
    """The number of shocks, in words; a laboratory cannot run a test without it."""
    if count is None:
        return v.row('Shocks to run', f'Not stated: give it under "{SHOCKS.label}"', None, 'warn')
    way = 'each way' if count['directions'] == 'both' else 'one way'
    return v.row('Shocks to run', f'{count["count"]} {way}, on each axis tested', None, 'info')


def _shape_of(project: Any, name: str) -> Shaped:
    made = project.provenance.get(name) or {}
    params = made.get('params') or {}
    if made.get('verb') == 'shape_shock':
        limits, reads, _notes = _limit_of(project, made['source'])
        # one from before several controls has the slope of its one shape alone
        slopes = params.get('slopes') or {'': params['slope']}
        with core_refusals():
            shapes = {dof: se.shape_srs(limit, slopes[dof], points=params.get('points'),
                                        band=params.get('band')) for dof, limit in limits.items()}
        out = Shaped(shapes, params['tolerance'], params['dof'], limits, reads,
                     project.provenance[made['source']]['params'], params.get('count'),
                     params.get('widening', 'keep'))
    elif made.get('verb') == 'margin_shock':
        under = _shape_of(project, made['source'])
        who = params['accepted']
        with core_refusals():
            shapes = {dof: shape.with_margin(
                params['margin_db'], params['why'],
                acceptance=None if who is None else Acceptance(who['by'], who['reason']))
                for dof, shape in under.shapes.items()}
        out = replace(under, shapes=shapes, count=params.get('count', under.count))
    else:
        raise refused(f'{name} was not made by Shape Shock, so the limit under it is not known')
    with core_refusals():
        spec = out.specification()
    _as_made(project, name, spec.abscissa, np.real(spec.ordinate))
    return out


def _shape_rows(dof: str, shape: se.ShapedShock) -> list[dict[str, Any]]:
    """What a shape is, a row each, with its control's DOF where there are several."""
    unit, margin = unit_text('acceleration'), float(shape.margin_db)
    of = f', {dof}' if dof else ''
    over = (('on average', shape.mean_overshoot_db), ('at most', float(shape.overshoot_db.max())))
    lined = [v.row(f'Straight lines{of}', float(shape.frequencies.size - 1), '', 'info')] \
        if shape.points is not None else [
            v.row(f'Slope{of}', shape.slope, 'dB/octave', 'info'),
            v.row(f'Knee{of}', 'none' if shape.knee is None else shape.knee,
                  None if shape.knee is None else 'Hz', 'info'),
            v.row(f'Plateau{of}', float(shape.levels[-1]), unit, 'info'),
            v.row(f'Segments{of}', float(shape.frequencies.size - 1), '', 'info')]
    return [*lined,
            *(v.row(f'Over the limit {how}{of}' + (', before the margin' if shape.margins else ''),
                    size, 'dB', 'info') for how, size in over),
            *(v.row(f'Over the limit {how}{of}, with the margin', size + margin, 'dB', 'info')
              for how, size in over if shape.margins)]


def _covers(shape: se.ShapedShock, asked: Sequence[float] | None) -> dict[str, Any]:
    f = shape.covered
    return v.row('Covers', f'{hertz(f[0], f[-1])}' + (
        '' if asked is None else f', the limit\'s lines around the {hertz(*asked)} '
        'asked for'), None, 'info')


def _breakpoints(shaped: Shaped) -> list[dict[str, Any]]:
    """The points the lines go through, with any margin: what defines the specification, in place
    of the grid it is written on. Levels are in m/s²; the slope is to the next point."""
    return [{**({'channel': dof} if dof else {}), 'frequency_hz': float(f), 'level': float(level),
             'slope_db_per_octave': slope}
            for dof, shape in shaped.shapes.items()
            for f, level, slope in zip(shape.frequencies, shape.levels,
                                       [*map(float, shape.slopes), None], strict=True)]


def _breakpoint_table(points: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return v.table('Breakpoints', ('Control', 'Frequency [Hz]', f'Level [{unit_text("acceleration")}]',
                                   'Slope to the next [dB/octave]'), [
        [each.get('channel', ''), f'{each["frequency_hz"]:.4g}', f'{each["level"]:.4g}',
         '' if each['slope_db_per_octave'] is None else
         f'{0.0 if abs(each["slope_db_per_octave"]) < 5e-4 else each["slope_db_per_octave"]:.4g}']
        for each in points])


def _band(low_high: Sequence[float]) -> str:
    return f'{low_high[0]:+g} and {low_high[1]:+g} dB'


def _tolerance_row(shaped: Shaped) -> dict[str, Any]:
    """The tolerance with its document, and what becomes of one that no module holds as it is."""
    full, held = se.TOLERANCES[shaped.tolerance], shaped.held_to()
    said = f'{full.name}: {_band(held.inner)}'
    if held.outer is not None:
        said += f' at {held.percent:g} % of the points, {_band(held.outer)} at the rest'
    top = max(float(shape.covered[-1]) for shape in shaped.shapes.values())
    if full.above is None or top <= full.above[0]:
        return v.row('Tolerance', said, None, 'info')
    if held.above is None:
        return v.row('Tolerance', f'{said} at every frequency, the tightest the document has; it '
                     f'allows {full.above[1]:+g} dB above {hertz(full.above[0])}', None, 'info')
    return v.row('Tolerance', f'{said}; it widens above {hertz(full.above[0])} to '
                 f'{full.above[1]:+g} dB. A test module holds one band over the whole target, so a '
                 'seed gives it the tightest and says so. To state the tightest in the '
                 f'specification too, choose it under "{WIDENING.label}"', None, 'warn')


def _tolerance_kept(shaped: Shaped) -> dict[str, Any]:
    """The tolerance as the record keeps it: what a sheet prints beside its document."""
    held = shaped.held_to()
    return {'name': held.name, 'stated': held.stated,
            'inner_db': [abs(each) for each in held.inner], 'inner_percent': held.percent,
            'outer_db': None if held.outer is None else [abs(each) for each in held.outer],
            'above_hz': None if held.above is None else held.above[0],
            'above_db': None if held.above is None else held.above[1],
            'widening': shaped.widening}


def _against(spec: Any, reads: Sequence[Read], each_own: bool = False
             ) -> tuple[dict[str, Any], list[str]]:
    """The specification against every record, the rejected ones too, and a note of each record
    that stands over it; with `each_own`, each channel against its own control's line."""
    rows, notes = [], []
    with core_refusals():
        found = [entry for k, dof in enumerate(map(str, spec.response_dof))
                 for entry in se.against_sources(spec, [each.event for each in reads], k)
                 if not each_own or entry['dof'] == dof]
    tables = {each.event.name for each in reads if each.event.shock is None}
    for each in found:
        close = each['closest_db']
        rows.append([each['event'], each['dof'], 'Rejected' if each['rejected'] else
                     'Not known' if each['event'] in tables else 'Valid',
                     str(each['points']), str(each['over_count']),
                     '' if close is None else f'{close:+.2f}',
                     '' if close is None else f'{each["closest_frequency"]:.4g}',
                     each['refused'] or ''])
        if each['over_count']:
            notes.append(se.at_dof(each['event'], each['dof']) +
                         f'{" (rejected)" if each["rejected"] else ""} stands over the '
                         f'specification at {each["over_count"]} of '
                         f'{count_of(each["points"], "line")}')
    return v.table('Against every record', (
        'Event', 'Channel', 'Validity', 'Lines judged', 'Lines over it', 'Closest [dB]',
        'At [Hz]', 'Not compared'), rows), notes


#: the most, in dB, a shape may stand over its limit before it takes a look where its
#: specification carries no upper tolerance. This project's own size: it equals the upper tolerance
#: MIL-STD-810H Method 516.8, 4.2.2.2 allows a shock spectrum at up to a tenth of its points, so past
#: it a test at the shape exactly would be out of tolerance had the limit been the specification
MOST_OVER_DB = 6.0


def _over_limit(name: str, shape: se.ShapedShock, spec: Any, record: int = 0
                ) -> list[SpecifyFinding]:
    """The finding of a shape that stands far over the limit it was shaped from: at some line by
    more than the upper tolerance its specification carries there, the abort's where it has one,
    or on average by more than Shape Profile allows a random profile at its default. It gives the
    most and the average."""
    f, over = np.asarray(shape.covered, dtype=float), np.asarray(shape.overshoot_db)
    upper = np.full(f.size, MOST_OVER_DB)
    edge = next((spec.limits[key] for key in ('abort_upper', 'warning_upper')
                 if key in spec.limits), None)
    if edge is not None:
        upper = np.interp(np.log(f), np.log(spec.abscissa), 20.0 * np.log10(
            np.asarray(edge)[record] / np.abs(np.asarray(spec.ordinate)[record])))
    k = int(np.argmax(over - upper))
    past, mean, wanted = over[k] > upper[k] + 1e-6, shape.mean_overshoot_db, ALLOWED.default
    if not past and mean <= wanted + 1e-6:
        return []
    if not past:
        k = int(np.argmax(over))
    allowed = ('the upper tolerance of its specification there' if edge is not None
               else 'this project\'s own')
    return [SpecifyFinding.of(
        'profile_overshoot', record_name=name,
        channel_name=str(spec.response_dof[record]) if len(spec.response_dof) > 1 else '', bands=((float(f[k]), float(f[k])),),
        measured=float(over[k]), unit='dB', measure=f'over the limit at {hertz(f[k])}',
        limit=float(upper[k]), severity='look',
        actions=('add_breakpoints', 'state_band') if shape.points is not None
        else ('steepen_slopes', 'state_band'),
        effect=('' if over.max() <= over[k] else f'It is over by at most {over.max():.2f} dB elsewhere. ')
               + f'What it is held against is {allowed}. On average it is over by {mean:.2f} dB, '
               f'against {wanted:g} dB. The test is more severe than the limit asks. '
               + ('More points, or a narrower band, may stand closer.' if shape.points is not None
                  else 'Straight lines, another slope or a narrower band may stand closer.'),
        facts={'most_db': float(over.max()), 'mean_db': float(mean), 'mean_wanted_db': wanted,
               'against_its_tolerance': edge is not None, 'by_points': shape.points is not None},
        details={'most_db': float(over.max()), 'mean_db': float(mean), 'mean_wanted_db': wanted})]


def _finish(project: Any, step: Any, added: str, shaped: Shaped, read: str, title: str,
            over: Sequence[SpecifyFinding] = (), asked: Sequence[float] | None = None
            ) -> list[dict[str, Any]]:
    """What a step that made a specification records of it, and its views; `over` is what was
    found of how far it stands over its limit, and `asked` the band a person stated."""
    spec = project[added]
    with core_refusals():
        severities = [se.pseudo_velocity(spec, k) for k in range(len(spec.response_dof))]
    table, notes = _against(spec, shaped.reads, '' not in shaped.shapes)
    found = [SpecifyFinding(**{**vars(f), 'record_name': added})
             for severity in severities for f in severity['findings']]
    found += se.timing_open(spec, added) + shock_record.too_long(spec, added)
    steep = [f'{f"{dof}: " if dof else ""}a line of {slope:.3g} dB per octave is steeper than '
             f'{max(se.SLOPES):g} and may have no pulse'
             for dof, shape in shaped.shapes.items() if shape.slope_free
             for slope in shape.slopes if abs(slope) > max(se.SLOPES) + 1e-6]
    notes += steep
    shapes, points = list(shaped.shapes.values()), _breakpoints(shaped)
    step.produced.append(added)
    step.of[added] = [read]
    step.note = '; '.join(f'{dof}: {shape.describe()}' if dof else shape.describe()
                          for dof, shape in shaped.shapes.items()) + (
        '' if shaped.count is None else f'; shocks to run: {_to_run(shaped.count)["value"]}')
    covered = shapes[0].covered
    step.quality = [{'record': read, 'findings': [f.as_dict() for f in (*found, *over)],
                     'notes': notes,
                     'overshoot_db': {'mean': max(each.mean_overshoot_db for each in shapes),
                                      'most': max(float(each.overshoot_db.max())
                                                  for each in shapes),
                                      'margin': float(shapes[0].margin_db)},
                     'breakpoints': points,
                     'covers_hz': [float(covered[0]), float(covered[-1])],
                     'srs': {key: shaped.recipe[key] for key in ('q', 'per_octave')},
                     'tolerance_band': _tolerance_kept(shaped),
                     'channels_pooled': _pooled(shaped.limits),
                     'records': len(_used(shaped.limits)),
                     'limit': [{**({'channel': dof} if dof else {}), **statistic_kept(limit.limit)}
                               for dof, limit in shaped.limits.items()],
                     'shocks_to_run': shaped.count}]
    peak = max(severity['peak'] for severity in severities)
    return [_limit_view(added, shaped.limits, shaped.reads, _specified(added, spec)),
            v.reading(title, [
                v.row('Added', added, None, 'info'), _channels_row(shaped.limits),
                *(row for dof, shape in shaped.shapes.items() for row in _shape_rows(dof, shape)),
                v.row('Margin', float(shapes[0].margin_db), 'dB', 'info'),
                _covers(shapes[0], asked), _tolerance_row(shaped),
                *_governs(shaped.limits), _to_run(shaped.count),
                v.row('Peak pseudo-velocity', peak, 'm/s', 'warn' if found else 'info')]),
            _breakpoint_table(points),
            table, *([_findings('Findings', [*found, *over])] if found or over else []),
            *_said(notes, [each.source for each in shaped.reads])]


def _slope_tried(limit: se.ShockLimit, band: Sequence[float] | None, slope: str,
                 points: int | None) -> tuple[se.ShapedShock, list[tuple[str, se.ShapedShock]]]:
    """The shape chosen over a limit, and every one it was chosen beside."""
    tried = [(f'{s:g}', se.shape_srs(limit, s, band=band)) for s in se.SLOPES]
    tried.append(('Fitted', se.shape_srs(limit, band=band)))
    if points is not None:
        tried.append(('Straight lines', se.shape_srs(limit, points=points, band=band)))
        return tried[-1][1], tried
    if slope == 'playable':
        return min((made for _said, made in tried[:-1]),
                   key=lambda made: made.mean_overshoot_db), tried
    return next(made for said, made in tried if said.lower() == slope), tried


def _bought(limits: Mapping[str, se.ShockLimit], band: Sequence[float] | None) -> str:
    """What each number of points leaves over a limit, in a sentence: the worst control's."""
    said, before = [], None
    for points in COUNTED:
        with core_refusals():
            made = [se.shape_srs(limit, points=points, band=band) for limit in limits.values()]
        costs = (max(each.mean_overshoot_db for each in made),
                 max(float(each.overshoot_db.max()) for each in made))
        if before is not None and before[0] - costs[0] < 0.05:
            break                                       # another point buys nothing to speak of
        said.append(f'{points} points {costs[0]:.1f} dB and {costs[1]:.1f} dB')
        before = costs
    return f'Over the limit on average and at most: {"; ".join(said)}'


#: the numbers of points listed before one is chosen. This project's own
COUNTED = range(2, 11)


def shape_shock(project: Any, params: Resolved) -> list[dict]:
    """`project.shape_shock`: a slope, a knee and a plateau with the least area over a limit and
    nowhere under it, or straight lines through a number of points, written with a named tolerance
    (`core.shock_environment.shape_srs`)."""
    name = params['limit']
    straight = params['slope'] == 'straight'
    if not straight and params['points'] is not None:
        raise refused(f'"{POINTS.label}" is for a shape of Straight lines; choose it under '
                      f'"{SLOPE.label}", or leave the points blank', detail=of_param('slope'))
    in_order(params['band_low'], params['band_high'], COVER_LOW.label.split(' (')[0],
             COVER_HIGH.label.split(' (')[0])
    band = None
    if params['band_low'] or params['band_high']:
        # an end left at 0 is the limit's own, the same over every control
        lines = next(iter(_limit_of(project, name)[0].values())).limit.frequencies
        band = [params['band_low'] or float(lines[0]), params['band_high'] or float(lines[-1])]
    points = params['points'] if straight else None
    if straight and points is None:
        raise bad_request('choose how many points the straight lines may have, the ends too, '
                          'under "Points allowed". ' + _bought(_limit_of(project, name)[0], band),
                          of_param('points'))
    with step_of(project, 'project.shape_shock', params, 'shape',
                 {'limit': _there(project, name)}) as step:
        limits, reads, _notes = _limit_of(project, name)
        if '' in limits:
            dof = typed_dof(params, name) or None
        elif params['dof'].strip():
            raise refused(f'{name} has a limit for each of {", ".join(limits)}, and each line is '
                          f'written at its own; leave "{DOF.called}" blank')
        else:
            dof = None
        with core_refusals():
            tried = {each: _slope_tried(limit, band, params['slope'], points)
                     for each, limit in limits.items()}
            shaped = Shaped({each: shape for each, (shape, _all) in tried.items()},
                            params['tolerance'], dof, limits, reads,
                            project.provenance[name]['params'], _count(params), params['widening'])
            spec = shaped.specification()
        base = re.sub(r' (?:shock )?limit(?= \(\d+\)$|$)', '', name)
        slopes = {each: None if shape.slope_free else shape.slope
                  for each, shape in shaped.shapes.items()}
        added = project._derive(name, spec, _called(base, 'shock specification'), recipe=(
            'shape_shock', {'limit': name, 'slope': next(iter(slopes.values())), 'slopes': slopes,
                            'points': points, 'band': band, 'tolerance': params['tolerance'],
                            'widening': params['widening'], 'dof': dof,
                            'count': _count(params)}))
        over = [each for k, shape in enumerate(shaped.shapes.values())
                for each in _over_limit(name, shape, spec, k)]
        views = _finish(project, step, added, shaped, name, 'Shape', over, band)
        chosen = se.TOLERANCES[params['tolerance']]
        step.presets = [{'name': f'{chosen.name} tolerance', 'reference':
                         f'{chosen.name}, {chosen.stated}', 'sets': {'tolerance': chosen.name}}]
    views.append(v.table('Slopes', ('Control', 'Slope [dB/octave]', 'Over the limit on average [dB]',
                                    'At most [dB]', 'Knee [Hz]', 'Chosen'),
                         [[each, said if made.points is not None else
                           f'{made.slope:.3g}' + (' (fitted)' if said == 'Fitted' else ''),
                           f'{made.mean_overshoot_db:.2f}', f'{made.overshoot_db.max():.2f}',
                           '' if made.knee is None else f'{made.knee:.4g}',
                           'Yes' if made is shape or (
                               points is None and made.slope == shape.slope
                               and made.slope_free == shape.slope_free) else '']
                          for each, (shape, every) in tried.items() for said, made in every]))
    return views


def margin_shock(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.margin_shock`: a shaped specification with a margin added to every level, as a
    specification of its own. One below zero takes a person's acceptance."""
    name, margin = params['specification'], params['margin_db']
    if margin == 0.0:
        raise refused('a margin of 0 dB changes nothing', detail=of_param('margin_db'))
    lowered = below_zero(project, params, [name], margin)
    with step_of(project, 'project.margin_shock', params, 'margin_duration',
                 {'specification': _there(project, name)}) as step:
        under = _shape_of(project, name)
        who = None if lowered is None else _accepted(project, params, lowered.name)
        with core_refusals():
            shaped = replace(under, count=_count(params, under.count), shapes={
                dof: shape.with_margin(margin, params['why'].strip(), acceptance=who)
                for dof, shape in under.shapes.items()})
            spec = shaped.specification()
        added = project._derive(name, spec, f'{name} {margin:+g} dB', recipe=('margin_shock', {
            'margin_db': margin, 'why': params['why'].strip(),
            'accepted': None if who is None else {'by': who.by, 'reason': who.reason},
            'count': shaped.count}))
        views = _finish(project, step, added, shaped, name, 'Margin')
        put_findings(step, name, [] if lowered is None else [lowered])
    return views


# ---- hand-off ------------------------------------------------------------------------------

WRITTEN_WITH = Param('tolerance', 'Tolerance', 'enum', default='', options=(
    Option('', 'The one it was written with'), *TOLERANCE.options))
DATA_DURATION = Param('duration', 'Effective duration of the data (0: the events\' median)',
                      'number', default=0.0, unit='s', min=0.0, step=0.001,
                      required_when='the specification was not made by Shape Shock')
HOLD = Param('hold_duration', 'Hold the effective duration', 'boolean', default=False)
SHARE_LOW = Param('duration_low', 'Duration allowed, at least', 'number',
                  default=100.0 * se.DURATION_RANGE[0], unit='%', min=1.0, max=1000.0, step=5.0)
SHARE_HIGH = Param('duration_high', 'Duration allowed, at most', 'number',
                   default=100.0 * se.DURATION_RANGE[1], unit='%', min=1.0, max=1000.0, step=5.0)


def _peaks(reading: Any) -> tuple[float, float, float]:
    """The largest acceleration, velocity and displacement either way, in SI."""
    return tuple(float(np.abs(row).max()) for row in (  # type: ignore[return-value]
        reading.acceleration, reading.velocity, reading.displacement))


def synthesize_pulse(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.synthesize_shock_pulse`: a sum of wavelets that meets a shock specification, its
    spectrum and its effective duration checked, with what it asks of a shaker. It is the
    signal `Project.generate_signal` makes with the same settings, and is recorded so."""
    from dataclasses import replace

    from hertzforge.core.shock_synthesis import suggested_rate
    from hertzforge.core.signals import SignalSettings

    name = params['specification']
    spec = project[name]
    wanted = params['duration']
    chained = wanted <= 0.0 or not params['tolerance']
    if chained and (project.provenance.get(name) or {}).get('verb') not in (
            'shape_shock', 'margin_shock'):
        raise refused(f'{name} was not made by Shape Shock: say its tolerance and the effective '
                      'duration of the data', detail=of_param('tolerance', 'duration'))
    with step_of(project, 'project.synthesize_shock_pulse', params, 'check_issue',
                 {'specification': _there(project, name) if chained else [name]}) as step:
        tolerance = params['tolerance']
        if chained:
            shaped = _shape_of(project, name)
            tolerance = tolerance or shaped.tolerance
            if wanted <= 0.0:
                # read again at the crest factor the pulse is read at, so the two compare
                reads, _notes = _events(project, {**shaped.recipe, 'crest': params['crest']})
                with core_refusals():
                    wanted = se.data_duration([each.event for each in reads],
                                              _used(shaped.limits))['median']
        settings = SignalSettings(
            kind='srs', sample_rate=params['sample_rate'] or suggested_rate(spec),
            half_cycles=params['half_cycles'], dofs=_dofs(params['dofs']),
            **{param.name: params[param.name] or None for param in STROKE_RATINGS})
        in_order(params['duration_low'], params['duration_high'], SHARE_LOW.label,
                 SHARE_HIGH.label, '%')
        shares = (params['duration_low'] / 100.0, params['duration_high'] / 100.0)

        def pulse(hold: bool) -> se.PulseCheck:
            return se.synthesize_pulse(
                spec, sample_rate=settings.sample_rate, tolerance=tolerance, duration=wanted,
                duration_range=shares, crest=params['crest'], hold_duration=hold,
                rating=settings.rating(), half_cycles=settings.half_cycles, dofs=settings.dofs,
                progress=hook())

        with core_refusals():
            check = pulse(params['hold_duration'])
        made = check.synthesis
        if params['record'] > len(made.channels):
            raise refused(f'the pulse has {count_of(len(made.channels), "channel")}; there is no '
                          f'channel '
                          f'{params["record"]}')
        if params['hold_duration']:
            settings = replace(settings, held_duration=wanted, duration_range=shares,
                               crest=params['crest'])
        notes = [f'{channel.dof}: {said}' for channel in made.channels
                 for said in channel.shortfalls()]
        for channel in made.channels:
            took, seen = check.duration[channel.dof], check.spectrum[channel.dof]
            if not took['met'] and channel.duration is None:
                notes.append(f'{channel.dof}: its effective duration, '
                             f'{1e3 * took["concentrated"]:.4g} ms, is outside the '
                             f'{low_to_high(*(1e3 * end for end in took["allowed"])):.4g} '
                             'ms the data allows' + ('' if params['hold_duration'] else
                                                    '; hold the duration to reach it'))
            if not seen['met']:
                notes.append(f'{channel.dof}: {seen["nominal_percent"]:.3g} % of its points are '
                             f'at or over the specification, and {seen["nominal_needed"]:.3g} % '
                             'are asked for' if seen['passed'] else
                             f'{channel.dof}: its spectrum is outside the tolerance')
        added = project._derive(name, made.history, after(name, 'pulse'),
                                recipe=('generate_signal', settings.to_dict()))
        step.produced.append(added)
        step.note = '; '.join(notes)
        step.quality = [{'record': name, 'notes': notes, 'pulse_peaks': {
            channel.dof: dict(zip(('acceleration', 'velocity', 'displacement'),
                                  _peaks(channel.reading), strict=True))
            for channel in made.channels}}]
        between = se.timing_open(spec, name)
        put_findings(step, name, between)
        step.presets = [{'name': f'{tolerance} tolerance',
                         'reference': f'{tolerance}, {se.TOLERANCES[tolerance].stated}',
                         'sets': {'tolerance': tolerance}}]
    k = params['record'] - 1
    channel = made.channels[k]
    took, seen = check.duration[channel.dof], check.spectrum[channel.dof]
    a, speed, moved = _peaks(channel.reading)
    rows = [v.row('Added', added, None, 'info'),
            v.row('Peak acceleration', a, unit_text('acceleration'), 'info'),
            v.row('Peak velocity', speed, 'm/s', 'info'),
            v.row('Peak displacement', moved, 'm', 'info')]
    if params['hold_duration']:
        try:
            plain = _peaks(pulse(False).synthesis.channels[k].reading)
        except ValueError as error:
            rows.append(v.row('Without holding the duration', str(error), None, 'info'))
        else:
            rows += [v.row('Peak acceleration without the hold', plain[0],
                           unit_text('acceleration'), 'info'),
                     v.row('Peak velocity without the hold', plain[1], 'm/s', 'info'),
                     v.row('Peak displacement without the hold', plain[2], 'm', 'info')]
    rows += [v.row('Effective duration TE', took['concentrated'], 's',
                   'pass' if took['met'] else 'warn'),
             v.row('Effective duration of the data', took['data'], 's', 'info'),
             v.row('Inside the tolerance', f'{seen["inside_count"]} of {count_of(seen["points"], "point")}',
                   None, 'pass' if seen['passed'] else 'warn'),
             v.row('At or over the specification', seen['nominal_percent'], '%',
                   'pass' if seen['met'] else 'warn')]
    table = v.table('Every channel', (
        'Channel', 'Peak acceleration [m/s²]', 'Peak velocity [m/s]', 'Peak displacement [m]',
        'TE [ms]', 'Meets both'), [
            [each.dof, *(f'{peak:.4g}' for peak in _peaks(each.reading)),
             f'{1e3 * check.duration[each.dof]["concentrated"]:.4g}',
             'Yes' if check.duration[each.dof]['met'] and check.spectrum[each.dof]['met']
             else 'No'] for each in made.channels])
    return [_synthesis_spectrum(made, k), _waveforms(added, made.history),
            v.reading(f'Pulse for {name}, {channel.dof}', rows), table,
            *([_findings('Findings', between)] if between else []), *_said(notes)]


EVENT = Param('event', 'Event', 'integer', default=1, min=1, step=1)
TAPER = Param('taper', 'Taper at each end', 'number', default=100.0 * se.TAPER, unit='%',
              min=0.0, max=50.0, step=1.0)


def replicate_shock(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.replicate_shock`: one measured event conditioned to be played as it was, every
    channel on one clock and nothing scaled (`core.shock_environment.replicate`). The range and the
    velocity change a person stated of the record in a step before are kept (`_as_before`)."""
    params, chosen, kept = _as_before(project, REPLICATE, params, (FULL_SCALE, KNOWN_CHANGE))
    name = params['source']
    windows = _windows(project, name)
    if params['event'] > len(windows):
        raise refused(f'{name} has {count_of(len(windows), "event")}; there is no event '
                      f'{params["event"]}')
    window = windows[params['event'] - 1]
    event = f'{name} event {params["event"]}'
    got, passed = by_dof(project, name, _dofs(params['dofs']) or ())
    history = got.history
    dofs = list(_dofs(params['dofs']) or _acceleration(history))
    ranges, notes = _ranges(project, name, params['full_scale'])
    screened = passed + ([f'{masked}: none of it is in the event']
                         if (masked := got.said(name)) else [])
    notes += screened
    change = _changes(params['known_change'])
    if 'known_change' in chosen and isinstance(change, Mapping):
        # stated of every channel of the record, of which this may read a few
        change = {dof: change[dof] for dof in dofs if dof in change} or None
    mark = _hash(project, name)
    condition = FindingName(f'Replicate {event} although clipped ({mark})',
                            key_of('replicate_clipped', event, mark))
    left = left_as_measured(project, params, name)
    with step_of(project, 'project.replicate_shock', params, 'combine',
                 {'source': [name]}) as step:
        step.chosen = chosen
        who = _accepted(project, params, condition)
        with core_refusals():
            try:
                made = se.replicate(
                    history, window, dofs=dofs, taper=params['taper'] / 100.0,
                    high_pass=params['high_pass'] or None, highest=params['highest'] or None,
                    full_scale={dof: ranges[dof] for dof in dofs if dof in ranges},
                    known_change=change, acceptance=who)
            except ValueError as error:
                if who is None and 'clipped' in str(error):
                    raise _asked(str(error), [condition]) from None
                raise
        findings = [*left, *(SpecifyFinding(**{**vars(f), 'record_name': event})
                             for f in made.findings), *ends_findings(made.specification, event)]
        added = project._derive(name, made.specification, after(event, 'replication'))
        step.produced.append(added)
        repairs = [{'kind': 'taper', 'channel': dof, 'seconds': made.taper,
                    'samples': 2 * round(made.taper * float(history.sample_rate))}
                   for dof in made.velocity]
        if made.high_pass is not None:
            repairs += [{'kind': 'high_pass', 'channel': dof, 'corner': made.high_pass,
                         'samples': made.specification.ordinate.shape[1]}
                        for dof in made.velocity]
        clock = np.asarray(history.abscissa)
        played = np.asarray(made.specification.abscissa)
        first, _stop = window.bounds(float(history.sample_rate))
        long = float(played[-1] - played[0])
        row = {dof: k for k, dof in enumerate(made.specification.response_dof)}
        step.quality = [{'record': name, 'channels': list(made.velocity), 'notes': notes,
                         'applied': applied(), 'test_seconds': long,
                         'part_kept_s': [float(clock[first]), float(clock[first]) + long],
                         'of_seconds': float(clock[-1] - clock[0]),
                         'sample_rate_hz': float(history.sample_rate),
                         'filters': {'high_pass_hz': made.high_pass, 'low_pass_hz': None,
                                     'order': None},
                         'scale': 1.0,
                         'peaks': [{'quantity': quantity, 'channel': dof, 'value': value,
                                    'limit': None, 'within': None}
                                   for dof, check in made.velocity.items()
                                   for quantity, value in (
                                       ('acceleration', float(np.max(np.abs(np.real(
                                           made.specification.ordinate[row[dof]]))))),
                                       ('velocity', float(check.peak_velocity)))],
                         'findings': [f.as_dict() for f in findings], 'repairs': repairs,
                         'taper_s': made.taper, 'change_db': made.change_db}]
        if made.acceptance is not None:
            # accepting the clipping to replicate it settles the findings that say it is clipped
            step.quality[0]['covers'] = [
                {'of': se.at_dof(event, dof), 'condition': condition, 'titles': titles}
                for dof in made.velocity
                if (titles := list(dict.fromkeys(f.title for f in findings
                                                 if f.channel_name == dof
                                                 and f.kind in se.CUT_OFF)))]
        step.note = '. '.join(['Nothing was scaled' + (
            '' if made.acceptance is None else f'; clipped, accepted by {made.acceptance.by}'
            + (f' ({made.acceptance.reason})' if made.acceptance.reason else '')), *screened,
                                *kept])
    rows = [[dof, f'{check.peak_velocity:.4g}', f'{check.end_velocity:.4g}',
             f'{made.change_db[dof]:.3g}'] for dof, check in made.velocity.items()]
    return [_waveforms(added, project[added]),
            v.reading(f'Replication of {event}', [
                v.row('Added', added, None, 'info'), v.row('Scale', 'none', None, 'info'),
                v.row('Taper at each end', made.taper, 's', 'info'),
                v.row('High-pass', 'none' if made.high_pass is None else made.high_pass,
                      None if made.high_pass is None else 'Hz', 'info'),
                *([] if made.acceptance is None else [
                    v.row('Clipped, accepted by', made.acceptance.by, None, 'warn')])]),
            v.table('Every channel', ('Channel', 'Peak velocity [m/s]',
                                      'Velocity at the end [m/s]',
                                      'Largest change to its SRS [dB]'), rows),
            *([_findings('Findings', findings)] if findings else []), *_kept_view(kept),
            *_said(notes)]


# ---- a preview's copy ----------------------------------------------------------------------


def preview_reads(project: Any, scratch: Any, params: dict[str, Any]) -> None:
    """Put on a preview's copy what these operations read beside the objects picked: the records
    named on lines, what a limit or a specification was made from, each one's recipe, and the
    channel table that states a record's ranges."""
    from hertzforge.core.data import TimeHistory

    picked = [params.get(key) or '' for key in ('source', 'table', 'limit', 'specification')]
    names = [each for name in (*picked, *_lines(params.get('more', ''))) if name in project
             for each in _chain(project, name) if each in project]
    for name in dict.fromkeys(names):
        if name not in scratch:
            scratch.add(name, copy.deepcopy(project[name]))
        if name in project.provenance:
            scratch.provenance[name] = copy.deepcopy(project.provenance[name])
        if name in project.made_from:
            scratch.made_from[name] = copy.deepcopy(project.made_from[name])
        found = project.channel_table_for(name) if isinstance(project[name], TimeHistory) else None
        if found is not None:
            if found[0] not in scratch:
                scratch.add(found[0], copy.deepcopy(found[1]))
            scratch.link(name, found[0])


OPERATIONS = all_whole((
    Operation(
        id='project.propose_shocks', title='Propose Shocks', workspace='specify',
        summary='The transients of a long record, found by a rule on its running rms against its '
                'own background: start, end, peak, what is kept ahead, and why each was picked. '
                'Only proposed until a person lists events or the rule is picked, and then '
                'marked on a copy. Propose Shocks in Several does several records in one step.',
        params=(*FIND, ACCEPT, LISTED, AFRESH, INSIDE), outputs=('spectrum', 'table', 'reading'),
        run=propose_shocks, previews=True, preview_reads=preview_reads),
    Operation(
        id='project.suggest_shock_settings', title='Suggest Shock Settings',
        workspace='specify',
        summary='The frequency grid, the band, the highest high-pass corner and the records to '
                'leave out that the measured shocks suggest, each with why. Nothing is applied.',
        params=(SOURCE, MORE, DOFS, Q, LOW, HIGH, PYROSHOCK, FULL_SCALE, KNOWN_CHANGE, CREST),
        outputs=('table', 'reading'), run=suggest_shock_settings),
    Operation(
        id='project.screen_shocks', title='Screen Shocks', workspace='specify',
        summary='Check every marked event of the records for lost samples, clipping, a zero '
                'shift, a velocity that does not come back, polarity and noise. Each finding '
                'has its size and what may be done. The range is read from the channel table.',
        params=(*READ, AFRESH, INSIDE), outputs=('table', 'reading'), run=screen_shocks),
    Operation(
        id='project.condition_shocks', title='Condition Shocks', workspace='specify',
        summary='A copy of a record with short gaps away from the peak filled with straight '
                'lines, named "event, channel" a line each, high-passed at 20 Hz or 0.1 % of '
                'the highest SRS frequency at most, or both. A gap in a pyroshock is not '
                'filled, and a zero shift is not corrected.',
        params=(SOURCE, SALVAGE, MOST_MISSING, HIGH_PASS, HIGHEST, PYROSHOCK, INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=condition_shocks, previews=True,
        preview_reads=preview_reads),
    Operation(
        id='project.reduce_shocks', title='Reduce Shocks', workspace='specify',
        summary='The maximax SRS of every valid event and channel at the Q and grid chosen, '
                'all over one band, with the effective durations. A rejected record is drawn '
                'and left out of the set.',
        params=(*READ, SIGNED, AFRESH, INSIDE), outputs=('spectrum', 'table', 'reading'),
        run=reduce_shocks,
        previews=True, preview_reads=preview_reads),
    Operation(
        id='project.limit_shocks', title='Shock Limit', workspace='specify',
        summary='The limit over every event and channel by the statistic chosen, held to a '
                'published floor when asked for. Records to leave out, or to use although '
                'rejected, are named "event, channel" a line each. One used although rejected '
                'takes a person\'s acceptance in the derivation. A shock response spectrum read '
                'from a table may be taken with the measured ones. Weights and uncertainty are the '
                'event\'s unless given, as "Name: number; Name: number".',
        params=(*READ, TABLE, EACH, *LIMITED_BY, AFRESH, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=limit_shocks, previews=True,
        preview_reads=preview_reads),
    Operation(
        id='project.shape_shock', title='Shape Shock', workspace='specify',
        summary='A shock specification over a shock limit: one slope, a knee and a plateau, or '
                'straight lines through a number of points, nowhere under the limit and as close '
                'to it as they allow, over the band stated, with the tolerance chosen. A limit '
                'for each channel gives a line for each control. Every record is read against it.',
        params=(LIMIT, SLOPE, POINTS, COVER_LOW, COVER_HIGH, TOLERANCE, WIDENING, DOF, SHOCKS,
                DIRECTIONS, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=shape_shock, previews=True,
        preview_reads=preview_reads),
    Operation(
        id='project.margin_shock', title='Add Shock Margin', workspace='specify',
        summary='A shaped shock specification with a margin added to every level, as a '
                'specification of its own. A margin below zero takes a person\'s acceptance '
                'in the derivation.',
        params=(SPECIFICATION, MARGIN, WHY, SHOCKS, DIRECTIONS, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=margin_shock, previews=True,
        preview_reads=preview_reads),
    Operation(
        id='project.synthesize_shock_pulse', title='Synthesize Shock Pulse',
        workspace='specify',
        summary='A pulse of wavelets that meets a shock specification, with its peak '
                'acceleration, velocity and displacement, and its effective duration against '
                'the data\'s. Holding the duration spreads the wavelets in time. That raised '
                'the peak velocity in the synthetic cases tried, so read the peaks first.',
        params=(SPECIFICATION, WRITTEN_WITH, SYNTHESIS_RATE, HALF_CYCLES, DATA_DURATION, HOLD,
                SHARE_LOW, SHARE_HIGH, CREST, *STROKE_RATINGS, DOFS, DRAWN, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=synthesize_pulse, previews=True,
        preview_reads=preview_reads),
    Operation(
        id='project.replicate_shock', title='Replicate Shock', workspace='specify',
        summary='One measured event conditioned to be played as it was: cut to its window, '
                'its offset removed and tapered at both ends, every channel on one clock. '
                'Nothing is scaled. A clipped one takes a person\'s acceptance in the '
                'derivation.',
        params=(SOURCE, EVENT, DOFS, TAPER, HIGH_PASS, HIGHEST, FULL_SCALE, KNOWN_CHANGE,
                INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=replicate_shock, previews=True,
        preview_reads=preview_reads),
))
