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
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from hertzforge.core import shock_environment as se
from hertzforge.core.derivation import acceptance_of
from hertzforge.core.environment import content_hash
from hertzforge.core.mission import Acceptance
from hertzforge.core.specify_findings import ACTIONS, SpecifyFinding

from . import views as v
from .descriptors import Operation, Option, Param
from .op_progress import hook
from .ops_environment import INSIDE, step_of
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
from .ops_specify import CONFIDENCE, COVERAGE, SIGMA, STATISTIC, K, listed_sources
from .protocol import bad_request, core_refusals, refused
from .waterfalls import unit_text

SOURCE = Param('source', 'Measured shocks', 'enum', options_from='objects:time_history')
#: the other records, a name to a line, read with the first as one set
MORE = Param('more', 'With', 'string', default='')
DOFS = Param('dofs', 'Channels, blank for all', 'string', default='')
TABLE = Param('table', 'With a table', 'enum', options_from='objects:shock_specification',
              default='')
#: the grid has no default in the mathematics, so it has none here: it is chosen
GRID = Param('per_octave', 'Frequency grid', 'enum', options=(
    Option('12', '1/12 octave'), Option('6', '1/6 octave')))
Q = Param('q', 'Q', 'number', default=10.0, min=0.5, step=1.0)
LOW = Param('low', 'From, 0 for the lowest the events hold', 'number', default=0.0, unit='Hz',
            min=0.0, step=5.0)
HIGH = Param('high', 'To, 0 for a tenth of the sample rate', 'number', default=0.0, unit='Hz',
             min=0.0, step=100.0)
PYROSHOCK = Param('pyroshock', 'Pyroshock', 'boolean', default=False)
FULL_SCALE = Param('full_scale', 'Range where the channel table states none, 0 for not known',
                   'number', default=0.0, min=0.0, unit='m/s²', quantity='acceleration')
KNOWN_CHANGE = Param('known_change', 'Velocity change the event had, blank for none', 'string',
                     default='', unit='m/s')
CREST = Param('crest', 'Crest factor of the duration', 'number', default=se.CREST, min=1.01,
              step=0.5)
READ = (SOURCE, MORE, DOFS, GRID, Q, LOW, HIGH, PYROSHOCK, FULL_SCALE, KNOWN_CHANGE, CREST)

FLOOR = Param('floor', 'Floor', 'enum', default='', options=(
    Option('', 'None'), *(Option(name, f'{name}: {each.over_mean_db:g} dB over the log mean')
                          for name, each in se.SHOCK_FLOORS.items())))
REJECT = Param('reject', 'Leave out', 'string', default='')
RESTORE = Param('restore', 'Use although rejected', 'string', default='')
BAND_LOW = Param('band_low', 'Limit from, 0 for the widest valid band', 'number', default=0.0,
                 unit='Hz', min=0.0, step=5.0)
BAND_HIGH = Param('band_high', 'Limit to, 0 for the widest valid band', 'number', default=0.0,
                  unit='Hz', min=0.0, step=100.0)

LIMIT = Param('limit', 'Shock limit', 'enum', options_from='objects:srs')
SLOPE = Param('slope', 'Slope', 'enum', default='playable', options=(
    Option('playable', 'The closest of 6, 9 and 12 dB per octave'),
    *(Option(f'{s:g}', f'{s:g} dB per octave') for s in se.SLOPES),
    Option('fitted', 'Fitted: may have no pulse over about 12')))
TOLERANCE = Param('tolerance', 'Tolerance', 'enum',
                  options=tuple(Option(name, name) for name in se.TOLERANCES))
DOF = Param('dof', 'Written at DOF, blank for the channels\' one', 'string', default='')

SPECIFICATION = Param('specification', 'Shock specification', 'enum',
                      options_from='objects:shock_specification')
MARGIN = Param('margin_db', 'Margin', 'number', unit='dB', step=1.0)
WHY = Param('why', 'Why', 'string', default='')

#: where each frequency grid is stated
GRIDS = {12: 'MIL-STD-810H, Method 516.8, 4.2.2.2',
         6: 'NASA-STD-7003A, 4.8; SMC-S-016, Table 4.7-1'}
LEVEL = v.axis('Peak response', unit_text('acceleration'), 'log')


# ---- what a person accepted ----------------------------------------------------------------


def _accepted(project: Any, params: Mapping[str, Any], condition: str) -> Acceptance | None:
    """Who accepted a condition by name in the derivation this is a step of, or, in a replay,
    in the record replayed (`core.derivation.acceptance_of`)."""
    name = params.get('derivation') or ''
    held = acceptance_of(project[name] if name else None, condition)
    return None if held is None else Acceptance(held['by'], held['text'])


def _asked(what: str, conditions: Iterable[str]) -> Exception:
    """The refusal of what only a person's acceptance allows, naming what clears it."""
    return refused(f'{what}. Run it as a step of a derivation in which a person accepted, by '
                   'name (project.accept_derivation_finding): '
                   + '; '.join(f'"{each}"' for each in conditions))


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


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.split('\n') if line.strip()]


def _sources(project: Any, params: Mapping[str, Any]) -> list[str]:
    from hertzforge.core.data import TimeHistory

    names = [params['source'], *_lines(params['more'])]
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
    listed = listed_sources(project, params.get('derivation') or '').get(name)
    if listed is not None and listed['class'] != 'table':
        raise refused(f'{name} is listed as {listed["class"]}, and a spectrum with no time '
                      'history behind it is a table: list it as one')
    if name in project.provenance or not (listed or is_inherited(project[name])):
        raise refused(f'{name} was not read from a table. Pick the records it was made from '
                      'instead, or list it in the event as a table')
    return [name]


def _changes(text: str) -> float | dict[str, float] | None:
    """'2.5' for every channel, or '1Z+ 2.5, 2Z+ -1' for each named, in m/s."""
    pieces = [piece.split() for piece in text.replace('\n', ',').split(',') if piece.strip()]
    try:
        if len(pieces) == 1 and len(pieces[0]) == 1:
            return float(pieces[0][0])
        return {dof: float(change) for dof, change in pieces} or None
    except ValueError:
        raise bad_request('a velocity change is a number, or a channel and a number each: '
                          '"1Z+ 2.5, 2Z+ -1"') from None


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
    if typed > 0.0:
        said = [] if not absent else [(f'{name}: the range of {", ".join(absent)} is the one '
                                      f'typed, {typed:.4g} m/s²; no channel table states it')]
        return {**stated, **dict.fromkeys(absent, typed)}, said
    return stated, [] if not absent else [
        (f'{name}: no range is stated for {", ".join(absent)}, so clipping was looked for by its '
        'shape alone')]


def _windows(project: Any, name: str) -> list[Any]:
    windows = list(project[name].shocks or ())
    if not windows:
        raise refused(f'{name} has no shocks marked: detect or mark them first '
                      '(project.detect_shocks, project.set_shock)')
    return windows


def _events(project: Any, held: Mapping[str, Any]) -> tuple[list[Read], list[str]]:
    """Every event of the records, read alike over one band, and what to say of the reading."""
    names = held['sources']
    windows = {name: _windows(project, name) for name in names}
    measured = {name: _acceleration(project[name]) for name in names}
    everywhere = {dof for each in measured.values() for dof in each}
    change = held['known_change']
    named = [*held['dofs'], *(change if isinstance(change, Mapping) else ())]
    absent = sorted(set(named) - everywhere)
    if absent:
        raise refused(f'no acceleration channel is at {", ".join(absent)}')
    low = held['low'] or max(1.0, *(1.0 / (each.stop - each.start)
                                    for found in windows.values() for each in found))
    high = held['high'] or min(float(project[name].sample_rate) for name in names) / 10.0
    out, notes = [], []
    for name in names:
        dofs = [dof for dof in measured[name] if not held['dofs'] or dof in held['dofs']]
        if not dofs:
            notes.append(f'{name} has none of the channels named and was not read')
            continue
        ranges, said = _ranges(project, name, held['full_scale'])
        notes += said
        for k, window in enumerate(windows[name], 1):
            with core_refusals():
                out.append(Read(name, k, se.reduce_event(
                    project[name], window, per_octave=held['per_octave'], q=held['q'], low=low,
                    high=high, name=f'{name} event {k}', dofs=dofs,
                    full_scale={dof: ranges[dof] for dof in dofs if dof in ranges},
                    known_change=({dof: change[dof] for dof in dofs if dof in change}
                                  if isinstance(change, Mapping) else change),
                    crest=held['crest'], pyroshock=held['pyroshock'])))
    for name in held.get('tables', ()):
        with core_refusals():
            out.append(Read(name, 1, se.table_event(
                project[name], per_octave=held['per_octave'], q=held['q'], low=low, high=high,
                name=name, dofs=held['dofs'] or None)))
    notes += [f'{each.event.name}, {said}' for each in out for said in each.event.not_judged]
    return out, notes


def _titles(event: se.ShockEvent, dof: str, rejecting: bool = True) -> str:
    return ', '.join(dict.fromkeys(f.title for f in event.findings if f.channel_name == dof
                                   and (not rejecting or f.default_action == 'reject_channel')))


def _held_against(event: se.ShockEvent, dof: str) -> list[str]:
    """What a person who uses a rejected record accepts: what rejects it, and what would hold
    an issue all the same."""
    return list(dict.fromkeys(f.title for f in event.findings if f.channel_name == dof and (
        f.default_action == 'reject_channel' or f.severity == 'blocks')))


def _use_although(project: Any, each: Read, dof: str) -> str:
    """The name under which a person accepts that a rejected record is used, whole."""
    return (f'Use {each.event.name}, {dof} although rejected: '
            f'{", ".join(_held_against(each.event, dof))} ({_hash(project, each.source)})')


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
            'durations': {f'{event.name}, {dof}': {'concentrated': took.concentrated,
                                                   'effective': took.effective}
                          for event in events for dof, took in event.durations.items()
                          if took is not None},
            'srs': {key: settings[key] for key in ('q', 'per_octave', 'low', 'high')},
            'notes': [said for said in notes if said.startswith((f'{name}:', f'{name} event ', f'{name}, '))]})
    return out


# ---- what is shown -------------------------------------------------------------------------


def _spans(finding: SpecifyFinding) -> str:
    said = [f'{a:.6g} to {b:.6g} s' for a, b in finding.times]
    return '; '.join(said + [f'{a:.4g} to {b:.4g} Hz' for a, b in finding.bands])


def _findings(title: str, findings: Iterable[SpecifyFinding]) -> dict[str, Any]:
    rows = []
    for f in findings:
        size = '' if f.measured is None else ' '.join(
            x for x in (f'{f.measured:.4g}', f.unit, f.measure) if x)
        rows.append([f.record_name, f.channel_name, f.title, size,
                     '' if f.limit is None else f'{f.limit:.4g}', _spans(f), f.effect,
                     ACTIONS[f.default_action], ' '.join(ACTIONS[each] for each in f.actions),
                     'Yes' if f.person_only else 'No'])
    return v.table(title, ('Event', 'Channel', 'Finding', 'Size', 'Against', 'Where', 'Effect',
                           'By default', 'Also allowed', 'A person must choose'), rows)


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
                *(('', '') if check is None else (f'{check.velocity_change:.4g}',
                                                  f'{check.end_velocity:.4g}'))])
    return v.table('Events', ('Event', 'Channel', 'Validity', 'TE [ms]', 'Te [ms]',
                              'Peak [m/s²]', 'Velocity change [m/s]', 'Velocity at the end [m/s]'),
                   rows)


def _curves(events: Sequence[se.ShockEvent], used: Sequence[tuple[str, str]] | None = None
            ) -> list[dict[str, Any]]:
    """Every record's maximax SRS, one that is not used saying so in its name."""
    out = []
    for event in events:
        srs = event.spectra['maximax']
        for i, dof in enumerate(event.dofs):
            out_of_it = (dof in event.rejected if used is None else (event.name, dof) not in used)
            if np.isfinite(srs.ordinate[i]).all():
                out.append(_positive(f'{event.name}, {dof}' + (' (left out)' if out_of_it else ''),
                                     'other' if out_of_it else 'measured', srs.abscissa,
                                     srs.ordinate[i]))
    return out


def _specified(name: str, spec: Any) -> list[dict[str, Any]]:
    x = np.asarray(spec.abscissa, dtype=float)
    out = [_positive(name, 'reference', x, np.real(spec.ordinate[0]))]
    for key, label, role in (('warning_lower', 'Inner band, lower', 'tolerance'),
                             ('warning_upper', 'Inner band, upper', 'tolerance'),
                             ('abort_lower', 'Outer band, lower', 'abort'),
                             ('abort_upper', 'Outer band, upper', 'abort')):
        if key in spec.limits:
            out.append(_positive(label, role, x, np.real(spec.limits[key][0])))
    return out


def _said(notes: Iterable[str]) -> list[dict[str, Any]]:
    rows = v.notes(list(dict.fromkeys(notes)), 'warn')
    return [v.reading('Notes', rows)] if rows else []


# ---- screen --------------------------------------------------------------------------------


def screen_shocks(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.screen_shocks`: every fault of every event, with its size and what may be done.
    Nothing is changed and nothing is made; run in a derivation, the findings are recorded."""
    held = _reading(project, params)
    with step_of(project, 'project.screen_shocks', params, 'screen',
                 {'source': held['sources'][:1], 'more': held['sources'][1:]}) as step:
        reads, notes = _events(project, held)
        step.quality, step.presets = _quality(reads, notes), _presets(held)
        rejected = [(each.event, dof) for each in reads for dof in each.event.rejected]
        total = sum(len(each.event.dofs) for each in reads)
        step.note = f'{len(rejected)} of {total} records are rejected'
    return [_findings('Findings', (f for each in reads for f in each.event.findings)),
            _durations(reads),
            v.reading('Validity', [
                v.row('Rejected', f'{len(rejected)} of {total} records', None,
                      'warn' if rejected else 'pass'),
                *(v.row(f'{event.name}, {dof}', _titles(event, dof), None, 'warn')
                  for event, dof in rejected)]), *_said(notes)]


SALVAGE = Param('salvage', 'Fill short gaps in', 'string', default='')
MOST_MISSING = Param('most_missing', 'Missing in all, at most', 'number',
                     default=100.0 * se.MISSING_SHARE, unit='%', min=0.1, max=50.0, step=1.0)
HIGH_PASS = Param('high_pass', 'High-pass at, 0 for none', 'number', default=0.0, unit='Hz',
                  min=0.0, step=0.1)
HIGHEST = Param('highest', 'Highest SRS frequency, 0 for a tenth of the sample rate', 'number',
                default=0.0, unit='Hz', min=0.0, step=100.0)


def _named_records(text: str, known: Mapping[str, Sequence[str]]) -> list[tuple[str, str]]:
    """The (event, DOF) records named on lines, 'Flight event 1, 1Z+', or every one of an event
    named alone."""
    out = []
    for line in _lines(text):
        if line in known:
            out += [(line, dof) for dof in known[line]]
            continue
        event, _comma, dof = (piece.strip() for piece in line.rpartition(','))
        if event not in known or dof not in known[event]:
            raise refused(f'there is no record {line!r}; name one as "event, channel": '
                          + ', '.join(f'"{name}, {dofs[0]}"' for name, dofs in known.items()))
        out.append((event, dof))
    return list(dict.fromkeys(out))


def condition_shocks(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.condition_shocks`: a copy of a record with short gaps filled by the rule of
    `core.shock_environment.salvage`, high-passed no higher than its ceiling, or both. The
    record itself stays as it was."""
    from hertzforge.core.data import TimeHistory
    from hertzforge.core.screening import high_pass

    name = params['source']
    corner = params['high_pass']
    if not params['salvage'].strip() and corner <= 0.0:
        raise refused('name a gap to fill or a corner to high-pass at')
    windows = _windows(project, name)
    with step_of(project, 'project.condition_shocks', params, 'screen',
                 {'source': [name]}) as step, core_refusals():
        made = project[name]
        rate = float(made.sample_rate)
        highest = params['highest'] or rate / 10.0
        dofs = _acceleration(made)
        repairs: list[dict[str, Any]] = []
        for event, dof in _named_records(params['salvage'], {
                f'{name} event {k}': dofs for k in range(1, len(windows) + 1)}):
            window = windows[int(event.rpartition(' ')[2]) - 1]
            first, last = window.bounds(rate)
            i = [str(each) for each in made.response_dof].index(dof)
            missing = int((~np.isfinite(made.ordinate[i, first:last])).sum())
            made, _held = se.salvage(made, window, dof, None, pyroshock=params['pyroshock'],
                                     most_missing=params['most_missing'] / 100.0)
            repairs.append({'kind': 'interpolate', 'channel': dof, 'event': event,
                            'samples': missing, 'share': missing / (last - first)})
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
                fields['comment'][i] = f'{fields["comment"][i]} high-pass at {corner:g} Hz'.strip()
                repairs.append({'kind': 'high_pass', 'channel': str(made.response_dof[i]),
                                'samples': int(done.valid.sum()), 'corner': corner,
                                'ceiling': ceiling})
            before, made = made, TimeHistory(made.abscissa, data, **fields)
            made.source, made.shocks = before.source, before.shocks
        added = project._derive(name, made, f'{name} conditioned')
        step.produced.append(added)
        step.quality = [{'record': name, 'channels': dofs, 'repairs': repairs}]
    rows = [[each['channel'], 'Gap filled with a straight line' if each['kind'] == 'interpolate'
             else f'High-pass at {each["corner"]:g} Hz, ceiling {each["ceiling"]:g} Hz',
             each.get('event', 'The whole record'), str(each['samples']),
             f'{100 * each["share"]:.3g} %' if 'share' in each else ''] for each in repairs]
    return [_waveforms(added, project[added]),
            v.table(f'Changed in {added}', ('Channel', 'Change', 'Where', 'Samples',
                                            'Share of the event'), rows),
            v.reading('Conditioned', [v.row('Added', added, None, 'info')])]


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
    reads, notes = _events(project, held)
    settings = reads[0].event.settings if reads else {}
    if not reads:
        raise refused('no event was read')
    low, high = settings['low'], settings['high']
    corner = se.highest_high_pass(high)
    rows = [['Frequency grid', '1/12 octave',
             (f'The finer of the two in use, and what {GRIDS[12]} asks for; 1/6 octave is enough '
             f'for {GRIDS[6]}')],
            ['From', f'{low:.4g} Hz', ('One over the shortest event, and at least 1 Hz: a lower '
             'line has less than one period in the window')],
            ['To', f'{high:.4g} Hz', ('A tenth of the lowest sample rate: over it the peaks fall '
             'between samples')],
            ['High-pass, at most', f'{corner:.4g} Hz',
             (f'20 Hz or 0.1 % of {high:.4g} Hz, whichever is lower: a higher corner can hide a '
             'zero shift. Use one only for drift; it does not correct a zero shift')]]
    for each in reads:
        event = each.event
        for dof in event.dofs:
            kinds = {f.kind for f in event.findings if f.channel_name == dof}
            if dof in event.rejected:
                fill = any(f.kind == 'gap_in_pulse' and 'interpolate' in f.actions
                           for f in event.findings if f.channel_name == dof)
                rows.append(['Fill the gap, or leave out' if fill else 'Leave out',
                             f'{event.name}, {dof}', _titles(event, dof)])
            elif kinds & {'near_range', 'polarity', 'no_noise_reference'}:
                rows.append(['Look at', f'{event.name}, {dof}', _titles(event, dof, False)])
    return [v.table('Suggested', ('Setting', 'Suggested', 'Because'), rows), *_said(notes)]


# ---- reduce --------------------------------------------------------------------------------


def reduce_shocks(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.reduce_shocks`: the maximax SRS of every valid event and channel, an SRS set per
    record, with the effective durations. A rejected one is drawn and is not in the set, so
    nothing that reads the set later uses it unseen."""
    from hertzforge.core.data import Srs

    held = _reading(project, params)
    with step_of(project, 'project.reduce_shocks', params, 'reduce',
                 {'source': held['sources'][:1], 'more': held['sources'][1:]}) as step:
        reads, notes = _events(project, held)
        added = []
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
                        f'; {good.size} of {srs.abscissa.size} lines stand over the noise'
                        + (f', from {good[0]:.4g} to {good[-1]:.4g} Hz' if good.size else '')))
                    blocks.append(event.name)
            if not rows:
                continue
            made = Srs(srs.abscissa, np.asarray(rows), response_dof=dofs,
                       ordinate_dim=['acceleration'] * len(rows), ordinate_unit=units,
                       comment=comments, block=blocks, q=held['q'], kind='maximax')
            added.append(project._derive(name, made, f'{name} shock SRS'))
        if not added:
            raise refused('every record is rejected: '
                          + '; '.join(note for note in notes if 'is not in the set' in note))
        step.produced += added
        step.quality, step.presets = _quality(reads, notes), _presets(held)
    settings = reads[0].event.settings
    return [v.spectrum('Maximax SRS of every record', FREQUENCY, LEVEL,
                       _curves([each.event for each in reads]), link='frequency'),
            _durations(reads),
            v.reading('Shock SRS', [
                *(v.row('Added', name, None, 'info') for name in added),
                v.row('Q', float(held['q']), '', 'info'),
                v.row('Grid', f'1/{held["per_octave"]} octave', None, 'info'),
                v.row('From', float(settings['low']), 'Hz', 'info'),
                v.row('To', float(settings['high']), 'Hz', 'info')]), *_said(notes)]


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


def _limit(project: Any, held: Mapping[str, Any]
           ) -> tuple[se.ShockLimit, list[Read], list[str]]:
    """The limit a recipe gives now, the events it is over, and what to say of it. The records
    left out and restored are held by record, event and channel, which a rename leaves alone."""
    reads, notes = _events(project, held)
    order = _order(held)
    names = {(order.index(each.source), each.number): each.event.name for each in reads}
    pairs = {key: [(names[record, number], dof) for record, number, dof in held[key]]
             for key in ('reject', 'restore')}
    who = held['accepted']
    with core_refusals():
        limit = se.limit_across(
            [each.event for each in reads], **held['statistic'], **pairs,
            acceptance=None if who is None else Acceptance(who['by'], who['reason']),
            floor=held['floor'] or None, band=None if held['band'] is None else
            tuple(held['band']))
    measured = {each.event.name for each in reads if each.event.shock is not None}
    if not any(name in measured for name, _dof in limit.used):
        raise refused('every measured record was left out, so only the table is left: use it as '
                      'the specification it is, or restore a record')
    return limit, reads, notes + limit.notes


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
            raise refused(f'{name}, {dof} is not rejected, so there is nothing to restore')
        condition = _use_although(project, each, dof)
        who = _accepted(project, params, condition)
        if who is None:
            waiting.append(condition)
        else:
            found.append((f'{name}, {dof}', who))
    if waiting:
        raise _asked('A record that a finding rejects is used only when a person accepts it',
                     waiting)
    if len(found) == 1:
        return {'by': found[0][1].by, 'reason': found[0][1].reason}
    return {'by': ', '.join(dict.fromkeys(who.by for _record, who in found)),
            'reason': '; '.join(f'{record}: {who.reason}' for record, who in found
                                if who.reason)}


def limit_shocks(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.limit_shocks`: the limit over every event and channel by a named statistic, held
    to a floor when one is asked for (`core.shock_environment.limit_across`)."""
    from hertzforge.core.data import Srs

    held = _reading(project, params)
    sources, order = held['sources'], _order(held)
    if (params['band_low'] > 0.0) != (params['band_high'] > 0.0):
        raise bad_request('a band has both ends, or neither')
    with step_of(project, 'project.limit_shocks', params, 'combine',
                 {'source': sources[:1], 'more': sources[1:],
                  'table': held['tables']}) as step:
        reads, _notes = _events(project, held)
        known = {each.event.name: each.event.dofs for each in reads}
        at = {each.event.name: (order.index(each.source), each.number) for each in reads}
        restore = _named_records(params['restore'], known)
        left = _named_records(params['reject'], known)
        held |= {
            'statistic': _statistic(params), 'floor': params['floor'],
            'band': [params['band_low'], params['band_high']] if params['band_low'] else None,
            'reject': [[*at[name], dof] for name, dof in left],
            'restore': [[*at[name], dof] for name, dof in restore],
            'accepted': _restoring(project, params, reads, restore)}
        limit, reads, notes = _limit(project, held)
        dofs = sorted({dof for _event, dof in limit.used})
        made = Srs(limit.limit.frequencies, limit.limit.levels[None, :],
                   response_dof=[dofs[0] if len(dofs) == 1 else ''],
                   ordinate_dim=['acceleration'],
                   ordinate_unit=[reads[0].event.spectra['maximax'].ordinate_unit[0]],
                   comment=[(f'{limit.limit.describe()}, maximax SRS at Q={held["q"]:g}, '
                            f'1/{held["per_octave"]} octave'
                            + ''.join(f', with the table {each}' for each in held['tables']))],
                   q=held['q'], kind='maximax')
        added = project._derive(sources[0], made, f'{sources[0]} shock limit',
                                recipe=('limit_shocks', held))
        step.produced.append(added)
        step.quality = _quality(reads, notes)
        for entry in step.quality:
            here = order.index(entry['record'])
            entry['used'] = [f'{name}, {dof}' for name, dof in limit.used if at[name][0] == here]
            entry['restored'] = [f'{name}, {dof}' for name, dof in limit.restored
                                 if at[name][0] == here]
            # what settles the findings on each (`core.derivation.settled_in_use`)
            entry['left_out'] = [f'{name}, {dof}' for name, dof in left
                                 if at[name][0] == here]
            entry['covers'] = [{'of': f'{each.event.name}, {dof}',
                                'condition': _use_although(project, each, dof),
                                'titles': _held_against(each.event, dof)}
                               for each in reads if each.source == entry['record']
                               for name, dof in restore if name == each.event.name]
        step.quality[0]['floor_governs'] = limit.floor_governs
        step.presets = _presets(held)
        if limit.floor is not None:
            step.quality[0]['over_mean_db'] = limit.floor.over_mean_db
            step.presets.append({'name': limit.floor.name, 'reference': limit.floor.reference,
                                 'sets': {'over_mean_db': limit.floor.over_mean_db}})
        step.note = '; '.join([limit.limit.describe(), *limit.notes])
    return [_limit_view(added, limit, reads), _limit_reading(added, limit, reads),
            _durations(reads), *_said(notes)]


def _limit_view(name: str, limit: se.ShockLimit, reads: Sequence[Read],
                also: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    f = limit.limit.frequencies
    return v.spectrum(f'{name} over {len(limit.used)} records', FREQUENCY, LEVEL, [
        *_curves([each.event for each in reads], limit.used),
        _positive('Envelope', 'other', f, limit.envelope.levels),
        _positive('Limit', 'limit', f, limit.limit.levels), *also], link='frequency')


def _governs(limit: se.ShockLimit) -> dict[str, Any]:
    if limit.floor is None:
        return v.row('Floor', 'None asked for', None, 'info')
    said = ', '.join(f'{a:.4g} to {b:.4g} Hz' for a, b in limit.floor_governs)
    return v.row(f'Floor of {limit.floor.name}', f'governs {said}' if said else
                 'governs nowhere', None, 'info')


def _limit_reading(added: str, limit: se.ShockLimit, reads: Sequence[Read]) -> dict[str, Any]:
    rows = [v.row('Added', added, None, 'info'),
            v.row('Limit', limit.limit.describe(), None, 'info'),
            v.row('From', limit.band[0], 'Hz', 'info'), v.row('To', limit.band[1], 'Hz', 'info'),
            _governs(limit)]
    with core_refusals():
        took = se.data_duration([each.event for each in reads], limit.used)
    rows += [v.row('Effective duration TE, median', took['median'], 's', 'info'),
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
        raise refused(f'{name} rests on {", ".join(gone)}, which is not in the project')
    return chain


def _as_made(project: Any, name: str, frequencies: Any, levels: Any) -> None:
    """Refuse an object that is not what its recipe gives now: one edited since, or one whose
    records changed."""
    now = project[name]
    x, y = np.asarray(now.abscissa, dtype=float), np.real(now.ordinate[0])
    if x.shape != np.shape(frequencies) or not (
            np.allclose(x, frequencies, rtol=1e-9, atol=0.0)
            and np.allclose(y, levels, rtol=1e-9, atol=0.0)):
        raise refused(f'{name} is not what its records and settings give now: it was edited, or '
                      'a record changed. Make it again')


def _limit_of(project: Any, name: str) -> tuple[se.ShockLimit, list[Read], list[str]]:
    made = project.provenance.get(name) or {}
    if made.get('verb') != 'limit_shocks':
        raise refused(f'{name} was not made by Shock Limit, so what it rests on is not known')
    found = _limit(project, made['params'])
    _as_made(project, name, found[0].limit.frequencies, found[0].limit.levels)
    return found


@dataclass(frozen=True, eq=False)
class Shaped:
    """A specification worked out again: its shape, the tolerance and the DOF it is written
    with, and the limit under it."""

    shape: se.ShapedShock
    tolerance: str
    dof: str | None
    limit: se.ShockLimit
    reads: list[Read]
    recipe: dict[str, Any]


def _shape_of(project: Any, name: str) -> Shaped:
    made = project.provenance.get(name) or {}
    params = made.get('params') or {}
    if made.get('verb') == 'shape_shock':
        limit, reads, _notes = _limit_of(project, made['source'])
        with core_refusals():
            shape = se.shape_srs(limit, params['slope'])
        out = Shaped(shape, params['tolerance'], params['dof'], limit, reads,
                     project.provenance[made['source']]['params'])
    elif made.get('verb') == 'margin_shock':
        under = _shape_of(project, made['source'])
        who = params['accepted']
        with core_refusals():
            shape = under.shape.with_margin(
                params['margin_db'], params['why'],
                acceptance=None if who is None else Acceptance(who['by'], who['reason']))
        out = Shaped(shape, under.tolerance, under.dof, under.limit, under.reads, under.recipe)
    else:
        raise refused(f'{name} was not made by Shape Shock, so the limit under it is not known')
    with core_refusals():
        spec = out.shape.specification(out.tolerance, out.dof)
    _as_made(project, name, spec.abscissa, np.real(spec.ordinate[0]))
    return out


def _shape_rows(shape: se.ShapedShock) -> list[dict[str, Any]]:
    unit = unit_text('acceleration')
    return [v.row('Slope', shape.slope, 'dB/octave', 'info'),
            v.row('Knee', 'none' if shape.knee is None else shape.knee,
                  None if shape.knee is None else 'Hz', 'info'),
            v.row('Plateau', float(shape.levels[-1]), unit, 'info'),
            v.row('Segments', float(shape.frequencies.size - 1), '', 'info'),
            v.row('Over the limit on average', shape.mean_overshoot_db, 'dB', 'info'),
            v.row('Over the limit at most', float(shape.overshoot_db.max()), 'dB', 'info'),
            v.row('Margin', float(shape.margin_db), 'dB', 'info')]


def _against(spec: Any, reads: Sequence[Read]) -> tuple[dict[str, Any], list[str]]:
    """The specification against every record, the rejected ones too, and a note of each record
    that stands over it."""
    rows, notes = [], []
    with core_refusals():
        found = se.against_sources(spec, [each.event for each in reads])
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
            notes.append(f'{each["event"]}, {each["dof"]}'
                         f'{" (rejected)" if each["rejected"] else ""} stands over the '
                         f'specification at {each["over_count"]} of {each["points"]} lines')
    return v.table('Against every record', (
        'Event', 'Channel', 'Validity', 'Lines judged', 'Lines over it', 'Closest [dB]',
        'At [Hz]', 'Not compared'), rows), notes


def _finish(project: Any, step: Any, added: str, shaped: Shaped, read: str,
            title: str) -> list[dict[str, Any]]:
    """What a step that made a specification records of it, and its views."""
    spec = project[added]
    with core_refusals():
        severity = se.pseudo_velocity(spec)
    table, notes = _against(spec, shaped.reads)
    found = [SpecifyFinding(**{**vars(f), 'record_name': added}) for f in severity['findings']]
    step.produced.append(added)
    step.note = shaped.shape.describe()
    step.quality = [{'record': read, 'findings': [f.as_dict() for f in found], 'notes': notes,
                     'overshoot_db': {'mean': shaped.shape.mean_overshoot_db,
                                      'most': float(shaped.shape.overshoot_db.max())}}]
    return [_limit_view(added, shaped.limit, shaped.reads, _specified(added, spec)),
            v.reading(title, [
                v.row('Added', added, None, 'info'), *_shape_rows(shaped.shape),
                _governs(shaped.limit),
                v.row('Peak pseudo-velocity', severity['peak'], 'm/s',
                      'warn' if found else 'info')]),
            table, *([_findings('Findings', found)] if found else []), *_said(notes)]


def shape_shock(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.shape_shock`: a slope, a knee and a plateau with the least area over a limit and
    nowhere under it, written with a named tolerance (`core.shock_environment.shape_srs`)."""
    name = params['limit']
    with step_of(project, 'project.shape_shock', params, 'shape',
                 {'limit': _there(project, name)}) as step:
        limit, reads, _notes = _limit_of(project, name)
        with core_refusals():
            tried = [(f'{s:g}', se.shape_srs(limit, s)) for s in se.SLOPES]
            tried.append(('Fitted', se.shape_srs(limit)))
            if params['slope'] == 'playable':
                shape = min((made for _said, made in tried[:-1]),
                            key=lambda made: made.mean_overshoot_db)
            elif params['slope'] == 'fitted':
                shape = tried[-1][1]
            else:
                shape = se.shape_srs(limit, float(params['slope']))
            dof = params['dof'].strip() or None
            spec = shape.specification(params['tolerance'], dof)
        base = name.removesuffix(' shock limit')
        added = project._derive(name, spec, f'{base} shock specification', recipe=(
            'shape_shock', {'limit': name, 'slope': None if shape.slope_free else shape.slope,
                            'tolerance': params['tolerance'], 'dof': dof}))
        views = _finish(project, step, added, Shaped(
            shape, params['tolerance'], dof, limit, reads,
            project.provenance[name]['params']), name, 'Shape')
        chosen = se.TOLERANCES[params['tolerance']]
        step.presets = [{'name': f'Tolerance of {chosen.name}', 'reference':
                         f'{chosen.name}, {chosen.stated}', 'sets': {'tolerance': chosen.name}}]
        if shape.slope_free and shape.slope > max(se.SLOPES):
            step.quality[0]['notes'].append(
                f'the fitted slope of {shape.slope:.3g} dB per octave is steeper than 12 and '
                'may have no pulse')
            views += _said(step.quality[0]['notes'][-1:])
    views.append(v.table('Slopes', ('Slope [dB/octave]', 'Over the limit on average [dB]',
                                    'At most [dB]', 'Knee [Hz]', 'Chosen'),
                         [[f'{made.slope:.3g}' + (' (fitted)' if said == 'Fitted' else ''),
                           f'{made.mean_overshoot_db:.2f}', f'{made.overshoot_db.max():.2f}',
                           '' if made.knee is None else f'{made.knee:.4g}',
                           'Yes' if made.slope == shape.slope
                           and made.slope_free == shape.slope_free else '']
                          for said, made in tried]))
    return views


def margin_shock(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.margin_shock`: a shaped specification with a margin added to every level, as a
    specification of its own. One below zero takes a person's acceptance."""
    name, margin = params['specification'], params['margin_db']
    if margin == 0.0:
        raise refused('a margin of 0 dB changes nothing')
    with step_of(project, 'project.margin_shock', params, 'margin_duration',
                 {'specification': _there(project, name)}) as step:
        under = _shape_of(project, name)
        who = None
        if margin < 0.0:
            condition = f'Margin of {margin:g} dB on {name} ({_hash(project, name)})'
            who = _accepted(project, params, condition)
            if who is None:
                raise _asked('A margin below zero is taken only when a person accepts it',
                             [condition])
        with core_refusals():
            shape = under.shape.with_margin(margin, params['why'].strip(), acceptance=who)
            spec = shape.specification(under.tolerance, under.dof)
        added = project._derive(name, spec, f'{name} {margin:+g} dB', recipe=('margin_shock', {
            'margin_db': margin, 'why': params['why'].strip(),
            'accepted': None if who is None else {'by': who.by, 'reason': who.reason}}))
        return _finish(project, step, added, Shaped(shape, under.tolerance, under.dof,
                                                    under.limit, under.reads, under.recipe),
                       name, 'Margin')


# ---- hand-off ------------------------------------------------------------------------------

WRITTEN_WITH = Param('tolerance', 'Tolerance', 'enum', default='', options=(
    Option('', 'The one it was written with'), *TOLERANCE.options))
DATA_DURATION = Param('duration', 'Effective duration of the data, 0 for the events\' median',
                      'number', default=0.0, unit='s', min=0.0, step=0.001)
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
                      'duration of the data')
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
                                              shaped.limit.used)['median']
        settings = SignalSettings(
            kind='srs', sample_rate=params['sample_rate'] or suggested_rate(spec),
            half_cycles=params['half_cycles'], dofs=_dofs(params['dofs']),
            **{param.name: params[param.name] or None for param in STROKE_RATINGS})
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
            raise refused(f'the pulse has {len(made.channels)} channels; there is no channel '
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
                             f'{1e3 * took["allowed"][0]:.4g} to {1e3 * took["allowed"][1]:.4g} '
                             'ms the data allows; hold the duration to reach it')
            if not seen['met']:
                notes.append(f'{channel.dof}: {seen["nominal_percent"]:.3g} % of its points are '
                             f'at or over the specification, and {seen["nominal_needed"]:.3g} % '
                             'are asked for' if seen['passed'] else
                             f'{channel.dof}: its spectrum is outside the tolerance')
        added = project._derive(name, made.history, f'{name} pulse',
                                recipe=('generate_signal', settings.to_dict()))
        step.produced.append(added)
        step.note = '; '.join(notes)
        step.quality = [{'record': name, 'notes': notes, 'pulse_peaks': {
            channel.dof: dict(zip(('acceleration', 'velocity', 'displacement'),
                                  _peaks(channel.reading), strict=True))
            for channel in made.channels}}]
        step.presets = [{'name': f'Tolerance of {tolerance}',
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
             v.row('Inside the tolerance', f'{seen["inside_count"]} of {seen["points"]} points',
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
            v.reading(f'Pulse for {name}, {channel.dof}', rows), table, *_said(notes)]


EVENT = Param('event', 'Event', 'integer', default=1, min=1, step=1)
TAPER = Param('taper', 'Taper at each end', 'number', default=100.0 * se.TAPER, unit='%',
              min=0.0, max=50.0, step=1.0)


def replicate_shock(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.replicate_shock`: one measured event conditioned to be played as it was, every
    channel on one clock and nothing scaled (`core.shock_environment.replicate`)."""
    name = params['source']
    windows = _windows(project, name)
    if params['event'] > len(windows):
        raise refused(f'{name} has {len(windows)} events; there is no event {params["event"]}')
    window = windows[params['event'] - 1]
    event = f'{name} event {params["event"]}'
    history = project[name]
    dofs = list(_dofs(params['dofs']) or _acceleration(history))
    ranges, notes = _ranges(project, name, params['full_scale'])
    change = _changes(params['known_change'])
    condition = f'Replicate {event} although clipped ({_hash(project, name)})'
    with step_of(project, 'project.replicate_shock', params, 'check_issue',
                 {'source': [name]}) as step:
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
        findings = [SpecifyFinding(**{**vars(f), 'record_name': event}) for f in made.findings]
        added = project._derive(name, made.specification, f'{event} replication')
        step.produced.append(added)
        repairs = [{'kind': 'taper', 'channel': dof, 'seconds': made.taper,
                    'samples': 2 * round(made.taper * float(history.sample_rate))}
                   for dof in made.velocity]
        if made.high_pass is not None:
            repairs += [{'kind': 'high_pass', 'channel': dof, 'corner': made.high_pass,
                         'samples': made.specification.ordinate.shape[1]}
                        for dof in made.velocity]
        step.quality = [{'record': name, 'channels': list(made.velocity), 'notes': notes,
                         'findings': [f.as_dict() for f in findings], 'repairs': repairs,
                         'taper_s': made.taper, 'change_db': made.change_db}]
        step.note = 'Nothing was scaled' + (
            '' if made.acceptance is None else f'; clipped, accepted by {made.acceptance.by}'
            + (f' ({made.acceptance.reason})' if made.acceptance.reason else ''))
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
            *([_findings('Findings', findings)] if findings else []), *_said(notes)]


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
        found = project.channel_table_for(name) if isinstance(project[name], TimeHistory) else None
        if found is not None:
            if found[0] not in scratch:
                scratch.add(found[0], copy.deepcopy(found[1]))
            scratch.link(name, found[0])


OPERATIONS = (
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
        params=(*READ, INSIDE), outputs=('table', 'reading'), run=screen_shocks),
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
        params=(*READ, INSIDE), outputs=('spectrum', 'table', 'reading'), run=reduce_shocks,
        previews=True, preview_reads=preview_reads),
    Operation(
        id='project.limit_shocks', title='Shock Limit', workspace='specify',
        summary='The limit over every event and channel by the statistic chosen, held to a '
                'published floor when asked for. Records to leave out, or to use although '
                'rejected, are named "event, channel" a line each. One used although rejected '
                'takes a person\'s acceptance in the derivation. A shock response spectrum read '
                'from a table may be taken with the measured ones.',
        params=(*READ, TABLE, STATISTIC, COVERAGE, CONFIDENCE, K, SIGMA, FLOOR, REJECT, RESTORE,
                BAND_LOW, BAND_HIGH, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=limit_shocks, previews=True,
        preview_reads=preview_reads),
    Operation(
        id='project.shape_shock', title='Shape Shock', workspace='specify',
        summary='A shock specification over a shock limit: one slope, a knee and a plateau, '
                'nowhere under the limit and as close to it as the slope allows, with the '
                'tolerance chosen. Every record is read against it.',
        params=(LIMIT, SLOPE, TOLERANCE, DOF, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=shape_shock, previews=True,
        preview_reads=preview_reads),
    Operation(
        id='project.margin_shock', title='Add Shock Margin', workspace='specify',
        summary='A shaped shock specification with a margin added to every level, as a '
                'specification of its own. A margin below zero takes a person\'s acceptance '
                'in the derivation.',
        params=(SPECIFICATION, MARGIN, WHY, INSIDE),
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
)
