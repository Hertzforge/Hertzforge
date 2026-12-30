"""Check and issue: what is still open in a derivation, whether a station can run what it made,
and an issued specification taken to the module that runs it.

Every operation here only looks. None writes a step, changes an object or sets anything up: a
check gives findings and no refusal, and what an issued specification fills of a module's setup
is what that module's own seed gives (`io.seeds`), which its screen puts into a draft once the
operator has seen it."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from typing import Any

from hertzforge.core.data import ShockSpecification, Specification
from hertzforge.core.derivation import (
    PEAKS_OVER,
    DerivationRecord,
    open_findings,
    refuse_stale,
    rests_on_simulated,
    superseded_findings,
)
from hertzforge.core.environment import Environment, made_for, nothing_changes
from hertzforge.core.ranges import hertz
from hertzforge.core.specify_check import (
    FORCE_OF_SEVERAL,
    MEASURES,
    QUANTITIES,
    StationAsk,
    cannot,
    check_station,
    drive_asks,
    from_asks,
    from_drives,
    from_limits,
)
from hertzforge.core.specify_findings import (
    ACTIONS,
    COUNTS,
    KINDS,
    SEVERITIES,
    SpecifyFinding,
    as_one,
    ways_out,
)
from hertzforge.core.wording import count_of
from hertzforge.units import pretty_unit

from . import display_units
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .ops_environment import (
    DERIVATION,
    INSIDE,
    STAGE_LABELS,
    field_of,
    offers_of,
    opens_of,
    step_of,
)
from .ops_sine_shock import STROKE_RATINGS
from .ops_specify_screen import actions_open, effects_open
from .protocol import core_refusals, of_param, refused, refusing
from .station_limits import (
    DRIVE_LIMIT,
    RUNS,
    SHAKERS,
    impossible,
    in_display,
    lasts_otherwise,
    rated,
    read_limits,
    runs_for,
)
from .whole_steps import all_whole

STATUS = {'blocks': 'fail', 'look': 'warn', 'note': 'info'}


def nothing_made(project: Any, record: DerivationRecord, event: Any) -> str:
    """That there is nothing to issue yet, in words; '' where there is."""
    if not any(step['produced'] for step in record.steps):
        return 'No: no step has made anything to issue yet'
    return '' if event is None or made_for(project, record, event) else \
        'No: no step has made a specification yet'


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


#: the shock operations, whose channels one operation leaves out, by event and channel
_SHOCKS = ('project.screen_shocks', 'project.reduce_shocks', 'project.limit_shocks')


def _cleared(record: DerivationRecord, each: Any) -> str:
    """What clears a finding, in words. No shock operation but the limit leaves a channel of
    an event out, so it is named there, by its title and its field's label, with what to type."""
    from .ops_specify_shock import OPERATIONS as SHOCK
    from .ops_specify_shock import REJECT

    found = re.search(r' \((.+?, [^(),]+)\)', each.finding)
    out = ACTIONS['reject_channel']
    ways = [] if each.kind not in KINDS else [
        way for way in ways_out(SpecifyFinding.of(each.kind))
        if way.rstrip('.').lower() in each.action.lower()]
    if each.step is None or found is None or out not in ways \
            or record.steps[each.step]['operation'] not in _SHOCKS:
        return each.clearing
    title = next(op.title for op in SHOCK if op.id == 'project.limit_shocks')
    typed = f'type "{found.group(1)}" under "{REJECT.label}" in {title}'
    others = [way for way in ways if way != out]
    said = typed if not others else (
        f'{as_one(others, f"do step {each.step + 1} again")}, or {typed}')
    return each._replace(action=said[0].upper() + said[1:]).clearing


@nothing_changes()
def of_one_kind(found: Sequence[Any]) -> dict[str, str]:
    """{the first finding of a kind: how many there are and where}, "24 at 4 channels: Drop A
    event 1 at 1Z+, 2Z+; Drop A event 2 at 1Z+", for each kind open more than once in a stage, or
    "3, for Flight 1, Flight 2, Flight 3" where each is of a whole record. The
    findings stay one a channel, each with its own size and its own acceptance; a list of them is
    read by its kinds."""
    kinds: dict[tuple, list[Any]] = {}
    for each in found:
        kinds.setdefault((each.stage, each.kind, each.severity, each.words.split(' (')[0]),
                         []).append(each)
    out = {}
    for held in kinds.values():
        at: dict[str, list[str]] = {}
        for each in held:
            where = _WHERE.match(each.words)
            record, _comma, channel = (where['where'] if where else '').rpartition(', ')
            at.setdefault(record, []).append(channel)
        places = list(dict.fromkeys(name for names in at.values() for name in names))
        if len(held) > 1 and set(at) == {''} and all(places):     # a record each, and no channel
            out[held[0].finding] = f'{len(held)}, for {", ".join(places)}'
        if len(held) < 2 or not all(at):
            continue
        channels = {each for names in at.values() for each in names}
        out[held[0].finding] = f'{len(held)} at {count_of(len(channels), "channel")}: ' + '; '.join(
            f'{record} at {", ".join(dict.fromkeys(names))}' for record, names in at.items())
    return out


#: where a finding is, in its words: "Skew (run 2, 1Z+): ...", after the name of its derivation where
#: this one rests on it
_WHERE = re.compile(r'(?:[^(:]*: )?[^(:]*\((?P<where>.+?)\)(?::|$|, at )')


def list_findings(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.open_findings`: everything open in a derivation, a row each in the order of the
    stages, with how much it matters and what clears it (`core.derivation.open_findings`). One of
    a screened record says which record and which of its findings it is, and what Apply Action
    takes for it, so that a screen can offer each beside it. `Id` is one finding's alone in its
    derivation (`OpenFinding.id`). `Finding` is the name it is accepted by, and `Shown` the same
    words with the unit of what a size is held against. `Steps` has every step a finding is
    about, `Step` the first of them. `Why it cannot be accepted` is empty where a person can.
    `Offers` holds, as JSON, what answers it in one press (`offers_of`), and `Opens` the
    forms of other stages its advice names (`opens_of`). `Field` holds, as JSON, the one field
    of its step that clears it (`field_of`).
    `Of this kind`, on the first of several of a kind, has how many there are and where.
    `specification` asks of one alone, such as an earlier one that is issued by choice.
    What a step found that a later one replaced is history: it is listed after the others, with
    the step in its place, and neither counts nor blocks."""
    name = params['derivation']
    record: DerivationRecord = project[name]
    from .ops_specify_redo import (  # it reads these
        accepting,
        adds_source,
        listed_findings,
        removals,
    )

    life = project.get(record.aliases.get(record.environment, record.environment))
    life = life if isinstance(life, Environment) else None
    event = None if life is None else next(
        (each for each in life.events if each['name'] == record.event), None)
    of = (params.get('specification') or '').strip()
    if of and of not in project:
        raise refused(f'{of} is not in the project')
    all_open = open_findings(project, record, life, event, of or None)
    found, held_as_one = listed_findings(project, record, all_open)
    blocks = sum(1 for each in found if each.severity == 'blocks')
    answers, effects = actions_open(project, record), effects_open(project, record)
    history = [[STAGE_LABELS[each.stage], each.finding,
                ', '.join(str(k + 1) for k in each.steps), str(by + 1), each.id,
                each.words]
               for each, by in superseded_findings(project, record, of or None)]
    unmade = '' if blocks or record.frozen else nothing_made(project, record, event)
    alike = of_one_kind(found)
    rows = [[STAGE_LABELS[each.stage], SEVERITIES[each.severity], each.finding,
             each.effect or effects.get(each.finding, ''),
             _cleared(record, each),
             'Yes' if accepts else 'No', '' if each.step is None else str(each.step + 1),
             *answers.get(each.finding, ('', '', '')), alike.get(each.finding, ''), each.id,
             each.words, ', '.join(str(k + 1) for k in each.steps), why_not,
             json.dumps(offers) if (offers := offers_of(name, each, held_as_one)
                                   + removals(project, name, record, all_open, each)) else '',
             json.dumps(opens) if (opens := opens_of(
                 name, record, each, '' if event is None else event['kind'])
                                  + adds_source(project, record, each)) else '',
             json.dumps(field) if (field := field_of(record, each)) else '']
            for each in found
            for accepts, why_not in [accepting(project, record, all_open, each)]]
    return ([v.reading(f'{name}, {record.describe()}', [
                v.row('Can be issued', 'It is issued' if record.frozen and record.intact else
                      f'No: {count_of(blocks, "finding")} to settle first' if blocks
                      else unmade or 'Nothing found stands in the way', None,
                      'fail' if blocks else 'warn' if unmade else 'pass'),
                v.row('Open findings', str(len(found)), None, 'info')]),
            v.table('Open findings', ('Stage', 'Matters', 'Finding', 'Effect', 'What clears it',
                                      'Can be accepted', 'Step', 'Record', 'Number',
                                      'Allowed actions', 'Of this kind', 'Id', 'Shown', 'Steps',
                                      'Why it cannot be accepted', 'Offers', 'Opens', 'Field'), rows),
            *([v.table('Superseded findings', ('Stage', 'Finding', 'Steps', 'Superseded by step',
                                               'Id', 'Shown'), history)] if history else [])])


# ---- feasibility ----------------------------------------------------------------------------

CHECK = 'project.check_feasibility'
CHECKED = Param('specification', 'Specification', 'enum',
                options_from='objects:specification|shock_specification|'
                             'transient_specification|sine_sweep_specification')
ACCELERATION = Param('acceleration', 'Acceleration (0: none)', 'number', default=0.0, min=0.0,
                     unit='m/s²', quantity='acceleration')
TONES = Param('tones', 'Tones (blank: those made with it)', 'enum', default='',
              options_from='objects:sine_sweep_specification')
FRF = Param('frf', 'FRF from the drives (blank: none)', 'enum', default='',
            options_from='objects:frf')
FORCE_IS = Param('force_is', 'The force limit is', 'enum', default='peak', options=(
    Option('peak', 'A peak'), Option('rms', 'An rms, for random')))
TRANSMISSIBILITY = Param('transmissibility', 'Transmissibility (blank: none)', 'enum',
                         default='', options_from='objects:frf')
PROFILES = Param('profiles', 'Limit profiles (blank: the specification\'s own)', 'enum',
                 default='', options_from='objects:specification|psd')

_DIMENSION = {'acceleration': 'acceleration', 'velocity': 'velocity', 'displacement': 'length',
              'force': 'force'}


def _finding_rows(found: Sequence[SpecifyFinding]) -> list[dict]:
    """A row for each finding, those of one kind against one limit in one, its channels listed."""
    alike: dict[tuple[Any, ...], list[SpecifyFinding]] = {}
    for k, each in enumerate(map(in_display, found)):
        one = each.measured is None or not each.channel_name
        alike.setdefault((k,) if one else (each.kind, each.measure, each.limit, each.unit,
                                           each.record_name), []).append(each)
    rows = []
    for same in alike.values():
        first = same[0]
        said = first.describe()
        if len(same) > 1:
            unit = f' {pretty_unit(first.unit or "")}'.rstrip()
            measure = f' {first.measure}'.rstrip()
            effects = {each.effect.partition(': ')[0].rstrip('.') for each in same}
            one = unit.removesuffix('s') if first.unit in COUNTS else unit
            said = (f'{first.title}: ' + ', '.join(
                f'{each.channel_name} {each.measured:.4g}{one if each.measured == 1.0 else unit}'
                for each in same) + measure
                + ('' if first.limit is None else f', against {first.limit:.4g}{unit}')
                + ''.join(f'. {effect}' for effect in sorted(effects)) + '.')
        rows.append(v.row(first.title, said, None, STATUS[first.severity]))
    return rows


def _can_be_run(project: Any, derivation: str, spec: Any, over: bool, missing: bool, first: str
                ) -> dict[str, Any]:
    """`realizable` of a specification of several channels once it is held to a station: the check's
    own verdict, and after it what the step that made the matrix said of the matrix alone."""
    if len({str(dof) for dof in spec.response_dof}) < 2:
        return {}
    record = project.get(derivation) if derivation else None
    made = next((entry['realizable'] for step in reversed(() if record is None else record.steps)
                 if step['operation'] != CHECK
                 for entry in step['quality'] if entry.get('realizable')), {})
    words = ('No: over a limit of the station, or short of the target, at Check Feasibility' if over
             else 'Not known: not all of it could be checked at Check Feasibility' if missing
             else 'Yes: within every limit given at Check Feasibility')
    if first:
        words += f' ({first})'
    if made.get('words'):
        words += f'. The matrix by itself: {made["words"][0].lower()}{made["words"][1:]}'
    return {'realizable': {**made, 'realizable': not over and made.get('realizable', True),
                           'words': words}}


def check_feasibility(project: Any, params: Resolved) -> list[dict]:
    """`project.check_feasibility`: a specification's peak acceleration, velocity, travel and
    force against the limits typed for a station (`core.specify_check.check_station`), and, with
    an FRF or a transmissibility, its drives and its notches. Nothing is changed. With an open
    derivation it is a step, which keeps what it found; a limit exceeded is a finding. A limit is
    compared with its own kind, a peak with the peak and an rms with the rms, as
    `project.tailor_feasibility` does."""
    from hertzforge.core.drive_prediction import predict_drives
    from hertzforge.core.limit_prediction import predict_limits
    from hertzforge.core.shaker import ShakerRating
    from hertzforge.core.stroke import amount
    from hertzforge.io.seeds import tones_as_made

    if params['derivation'] and project[params['derivation']].frozen:
        params = params.with_values({**params, 'derivation': ''})
    name = params['specification']
    spec = project[name]
    given = {param.name: params[param.name] or None for param in STROKE_RATINGS}
    force_rms = given.pop('force') if params['force_is'] == 'rms' else None
    rating = refusing(lambda: ShakerRating(**given))
    density = isinstance(spec, Specification)
    duration, lasts = runs_for(project, name, params['duration'], params['derivation'])
    tones = params['tones'] or (refusing(lambda: tones_as_made(project, name))
                                if density else None)
    if tones and not density:
        raise refused(f'{name} is not a random specification, so no tones run with it')
    checked = refusing(lambda: check_station(
        spec, rating=rating, acceleration=params['acceleration'] or None,
        duration=duration, tones=project[tones] if tones else None,
        force_random_rms=force_rms))
    us = display_units.words_system()
    found, said = list(checked.findings), list(checked.notes)
    if rests_on_simulated(project, name):
        said.append('The specification rests on simulated data.')
    if density:
        said += [lasts] if lasts else lasts_otherwise(
            project, name, duration, params['derivation'])
    if tones:
        said.append(f'The tones are those of {tones}.')
    at_drives: list[StationAsk] = []

    first = ''

    def drives(frf: Any) -> list[SpecifyFinding]:
        nonlocal first
        predicted = predict_drives(frf, spec, duration=duration)
        kind = predicted.drive_quantity
        limits = read_limits(params['shakers'], params['drive_limit'], rating, kind)
        predicted, unheld = rated(predicted, limits, duration)
        at_drives.extend(drive_asks(predicted, checked, force_rms))
        first = impossible({each.channel: (each.peak, each.rating) for each in predicted.demands
                            if each.kind == 'drive'}, kind, duration)
        if len({row['channel'] for row in checked.peaks}) > 1:
            # the drives are what says the force on each shaker: said of them, not of the controls
            found[:] = [each for each in found if FORCE_OF_SEVERAL not in each.effect]
            checked.peaks[:] = [row for row in checked.peaks
                                if row['quantity'] != 'force' or row['value'] is not None]
            for title, asked in (('Peak velocity', 'velocity'), ('Peak travel each way', 'stroke')):
                judged = {each.channel for each in predicted.demands
                          if each.kind == asked and each.rating is not None}
                if judged == set(predicted.drives):         # held where it is each shaker's own
                    found[:] = [each for each in found
                                if not each.effect.startswith(f'{title}: no ')]
            if kind != 'force' and rating.force is None and not force_rms \
                    and not any('force' in each for each in limits.rating.values()):
                unheld.append(('force', 'The force at each shaker: no force limit was given', {}))
            elif force_rms and rating.moving_mass is None and not any(
                    'moving_mass' in each for each in limits.rating.values()):
                unheld.append((
                    'moving_mass', 'The random rms force limit: it needs the moving mass', {}))
        return [*from_asks(at_drives), *from_drives(replace(predicted, demands=[])),
                *(cannot(what, words, **names) for what, words, names in unheld)]

    for wanted, how in (('frf', drives),
                        ('transmissibility', lambda frf: from_limits(predict_limits(
            frf, spec, project[params['profiles']] if params['profiles'] else None)))):
        if not params[wanted]:
            continue
        if not density:
            found.append(SpecifyFinding.of('cannot_check', facts={
                'what': wanted, 'from': params[wanted]}, effect=(
                f'{params[wanted]} predicts a random specification\'s '
                f'{"drives" if wanted == "frf" else "notches"} and no other\'s')))
            continue
        try:
            found += how(project[params[wanted]])
        except ValueError as error:
            typed = '' if wanted != 'frf' or not (params['drive_limit'] or params['shakers']) else (
                '. The drive limits typed were not held to anything; Predict Drive predicts the '
                'drives from the same FRF and says more of what it needs')
            found.append(SpecifyFinding.of(
                'cannot_check', facts={'what': wanted, 'from': params[wanted]},
                effect=f'{params[wanted]}: {str(error).rstrip(".")}{typed}'))
    # what no shaker can give first, then the rest that is over, then what was not checked
    found.sort(key=lambda each: (each.kind == 'cannot_check', each.kind != 'peak_drive'))
    over = any(each.kind != 'cannot_check' for each in found)
    missing = any(each.kind == 'cannot_check' for each in found)
    # a peak within every limit is no word on the drive, which stops more tests than any of them
    unread = [] if at_drives else [
        ('The drive in volts: it takes an FRF measured on the test article. Without one, the '
         'test\'s own identification says the volts before the first level')]
    if isinstance(spec, ShockSpecification):
        unread.append('Whether the pulses of an SRS test reach this spectrum: the SRS setup says '
                      'so, band by band, when it takes the seed')
    verdict = ('Over a limit, or short of the target' if over else
               'Not all of it could be checked' if missing else
               'Within every limit given; the drive in volts was not checked' if unread else
               'Within every limit given')
    def row(channel: str, title: str, measure: str, value: Any, limit: Any, within: Any,
            rms: Any, peak: Any, written: Any) -> list[str]:
        return [channel, title, 'Cannot check' if value is None else written(value),
                'None given' if limit is None else f'{written(limit)}, {MEASURES[measure].lower()}',
                '' if value is None or limit is None else f'{100.0 * value / limit:.0f} %',
                {True: 'Within', False: 'Over', None: 'Cannot check'}[within],
                MEASURES[measure], '' if rms is None else written(rms),
                '' if peak is None else written(peak),
                '' if not rms or peak is None else f'{peak / rms:.2f}']

    reads = {key: [params[key]] for key in ('specification', 'frf', 'transmissibility', 'profiles')
             if params[key]}
    with step_of(project, CHECK, params, 'check_issue', {
            **reads, **({'tones': [tones]} if tones else {})}) as step:
        step.note = f'{verdict}.'
        step.quality.append({'record': name, 'notes': [verdict], 'findings': [
            replace(each, record_name=each.record_name or name).as_dict() for each in found],
            # a sweep's or a shock's peaks are its own, however long it runs
            **({PEAKS_OVER: duration} if density else {}),
            **_can_be_run(project, params['derivation'], spec, over, missing, first)})

    relative = ' against the body' if rating.body_share else ''
    if relative:
        said.append(f'Velocity and travel are of the table against the shaker body, which moves too: '
                    f'{1.0 + rating.body_share:.4g} times those of the table over the ground.')
    rows = [row(each['channel'], QUANTITIES[each['quantity']][0].replace(
                    'Peak force', 'Force' if each['measure'] == 'rms' else 'Peak force')
                + (relative if each['quantity'] in ('velocity', 'displacement') else ''),
                each['measure'], each['value'], each['limit'], each['within'], each['rms'],
                each['peak'], partial(amount, dimension=_DIMENSION[each['quantity']],
                                      unit_system=us)) for each in checked.peaks]
    in_shown = {'N': 'force', 'm/s': 'velocity', 'm': 'length'}
    rows += [row(each.channel, each.quantity, each.measure, each.value, each.limit, each.within,
                 each.rms, each.peak,
                 partial(amount, dimension=in_shown[each.unit], unit_system=us)
                 if each.unit in in_shown else lambda value, unit=each.unit: f'{value:.3g} {unit}')
             for each in at_drives]
    return [v.reading(f'Feasibility of {name}', [
                *([v.row('Drive over the limit', f'{first}. No shaker given can play it', None,
                         'fail')] if first else []),
                v.row('Verdict', verdict, None, 'fail' if over else 'warn' if missing else 'pass'),
                *(v.row('Not checked', each, None, 'info') for each in unread),
                *_finding_rows([each for each in found if not first or each.kind != 'peak_drive']),
                *v.notes(said)]),
            v.table(f'What {name} asks of the station',
                    ('Channel', 'Quantity', 'Asked', 'Limit', 'Of the limit', 'Verdict',
                     'Compared as', 'Rms', 'Peak', 'Peak over rms'), rows)]


# ---- an issued specification to the module that runs it -------------------------------------

#: each module a seed fills: its name on the screens, and the kinds of object it takes
MODULES = {
    'random': ('Random', 'specification'),
    'sine': ('Sine', 'sine_sweep_specification'),
    'srs': ('SRS', 'shock_specification'),
    'classical_shock': ('Classical Shock', 'transient_specification'),
    'twr': ('TWR', 'transient_specification'),
    'mixed': ('Mixed Mode', 'specification'),
    'mimo_random': ('MIMO Random', 'specification'),
    'mimo_sine': ('MIMO Sine', 'sine_sweep_specification'),
    'mimo_shock': ('MIMO Shock', 'shock_specification'),
    'mimo_mixed': ('MIMO Mixed Mode', 'specification'),
    'mimo_twr': ('MIMO TWR', 'transient_specification'),
    'playback': ('Playback', 'transient_specification'),
}


def _module_lines(params: Any) -> dict[str, Any] | None:
    """The module's lines a person chose for a matrix; None where neither number is given."""
    rate, points = float(params.get('rate_hz') or 0.0), int(params.get('frame_points') or 0)
    if bool(rate) != bool(points):
        raise refused('A sample rate and a frame go together: give both, or neither to keep the '
                      'specification\'s own lines', detail=of_param('rate_hz', 'frame_points'))
    return {'fs_hz': rate, 'n_pts': points} if rate else None


def _lines_said(part: Any) -> list[dict]:
    """Whether the module runs the specification's lines, and the lines offered where not."""
    found = part.get('lines')
    if found is None or 'on_lines' in part['origin']:
        return []
    if found['as_specified']:
        return [v.row('Lines', 'The module runs the specification\'s own', None, 'pass')]
    offer = found['offer']
    said = (f'none the module runs holds it: {found["why"]}' if offer is None else
            f'type {hertz(offer["fs_hz"])} and {offer["n_pts"]} points to have it '
            f'{offer["words"]}')
    return [v.row('Lines', f'The rate and frame stay as the module has them; {said}', None, 'warn')]


def _issue_to(module: str) -> Any:
    """The run of the operation that takes an issued specification to `module`."""
    title = MODULES[module][0]

    def run(project: Any, params: dict[str, Any]) -> list[dict]:
        from hertzforge.io import seeds

        name = params['specification']
        issue = seeds.issue_of(project, name)
        if issue is None:
            with core_refusals():
                refuse_stale(project, name)
            raise refused(f'{name} is not issued; issue its derivation first')
        if issue['state']:
            raise refused(f'{name} is not as revision {issue["revision"]} issued it: '
                          + '; '.join(each[0].lower() + each[1:] for each in issue['state']))
        tones = None
        if module in seeds.WITH_TONES:
            tones = params['tones'] or seeds.tones_with(project, name)
        lines = _module_lines(params)
        with core_refusals():
            part = seeds.seed(project, name, module, channel=params.get('channel') or None,
                              record=params.get('record', 1) - 1,
                              units=params.get('units') or None, tones=tones, lines=lines)
        seeds.discard(part)
        found = [SpecifyFinding.from_dict(each) for each in part.get('findings', [])]
        words = {each.describe() for each in found}
        said = [note for note in part['notes'] if note not in words]
        if module in seeds.WITH_TONES:
            said.append(f'the tones are those of {tones}' if tones else
                        'it was issued with no tones, so this is the random alone')
        superseded = issue['latest'] != issue['revision']
        rows = [v.row('Issued as', f'Revision {issue["revision"]} of {issue["event"]}, from '
                                   f'{issue["environment"]}', None, 'info'),
                v.row('Now', f'Superseded by revision {issue["latest"]}' if superseded
                      else 'As issued', None, 'warn' if superseded else 'pass'),
                v.row('Fills', _sentence(part['origin']['fills']), None, 'info'),
                v.row('Next', f'Take {name} as the seed on the {title} screen, which shows every '
                              'change before its draft takes it', None, 'info'),
                *_lines_said(part),
                *_finding_rows(found), *v.notes(said)]
        filled = [[each['label'] if k == 0 else '', line] for each in seeds.shown(part, project)
                  for k, line in enumerate(each['lines'])]
        return [v.reading(f'{name} to {title}', rows),
                v.table(f'What it fills in {title}', ('Setting', 'Value'), filled),
                v.table('Limits the operator types', ('Limit', 'Value'),
                        [[each['words'], line] for each in part['protective']
                         for line in seeds.value_said(each['path'].split('.')[-1],
                                                      each['value'])]),
                v.table(f'What it leaves in {title}', ('Setting', 'Specification', 'Why'),
                        [[each['label'], '; '.join(each['lines']), each['why']]
                         for each in part['not_filled']])]

    run.__doc__ = (f'`project.issue_to_{module}`: what an issued specification fills of a '
                   f'{title} setup, as that module\'s seed gives it (`io.seeds.seed`), with the '
                   'revision and the hash of its derivation. Nothing is set up.')
    return run


CHANNEL = Param('channel', 'Channel (blank: where all agree)', 'string', default='')
RECORD = Param('record', 'Record', 'integer', default=1, min=1, step=1)
UNITS = Param('units', 'Control unit', 'enum', default='g', options=(
    Option('g', 'In g'), Option('m/s^2', 'In m/s²')))
RATE_HZ = Param('rate_hz', 'Module\'s sample rate (0: the specification\'s lines)',
                'number', default=0.0, min=0.0, unit='Hz')
FRAME_POINTS = Param('frame_points', 'Module\'s frame (0: the specification\'s lines)',
                     'integer', default=0, min=0, step=1, unit='samples')
_MORE = {'random': (CHANNEL,), 'sine': (CHANNEL,), 'srs': (CHANNEL,), 'classical_shock': (RECORD,),
         'twr': (RECORD, UNITS), 'mixed': (TONES, CHANNEL), 'mimo_mixed': (TONES, RATE_HZ, FRAME_POINTS),
         'mimo_random': (RATE_HZ, FRAME_POINTS), 'mimo_twr': (UNITS,)}


#: what is issued of each kind, for the form of a module that takes another
_ISSUED = {'specification': 'a random specification', 'sine_sweep_specification':
           'a sine specification', 'shock_specification': 'a shock specification, which is a '
           'response spectrum', 'transient_specification': 'a waveform'}


def _elsewhere(module: str) -> tuple[tuple[str, str], ...]:
    """Where what is issued goes when it is of no kind `module` takes."""
    out = []
    for kind, said in _ISSUED.items():
        if kind == MODULES[module][1]:
            continue
        takes = [f'Issue to {title}' for title, takes in MODULES.values() if takes == kind]
        says = f'What is issued is {said}: use {", ".join(takes[:-1])} or {takes[-1]}.'
        if kind == 'shock_specification' and module in ('classical_shock', 'twr'):
            says += (f' For {MODULES[module][0]}, play a measured pulse: make it with '
                     'Replicate Shock and issue that.')
        out.append((f'verb:issued_{kind}', says))
    return tuple(out)


def _to(module: str) -> Operation:
    title, kinds = MODULES[module]
    return Operation(
        id=f'project.issue_to_{module}', title=f'Issue to {title}', workspace='specify',
        summary=f'What an issued specification fills of a {title} setup, with its revision and '
                'the hash of its derivation. Nothing is set up here.',
        params=(Param('specification', 'Issued specification', 'enum',
                      options_from=f'verb:issued_{kinds}', issued=True,
                      issued_elsewhere=_elsewhere(module)), *_MORE.get(module, ())),
        outputs=('reading', 'table'), run=_issue_to(module))


OPERATIONS = all_whole((
    Operation(
        id='project.open_findings', title='Open Findings', workspace='specify',
        summary='Everything still open in a derivation, stage by stage: how much each matters, '
                'what it would do and what clears it.',
        params=(DERIVATION, Param('specification', 'Of one specification (empty: every one an '
                                                   'issue could take)', 'string', default='')),
        outputs=('reading', 'table'), run=list_findings),
    Operation(
        id=CHECK, title='Check Feasibility', workspace='specify',
        summary='A specification\'s peak acceleration, velocity, travel and force against a '
                'station\'s limits, and its drives and notches where an FRF is given. It says '
                'what it cannot check.',
        params=(CHECKED, ACCELERATION, *STROKE_RATINGS, FORCE_IS, RUNS, TONES, FRF, DRIVE_LIMIT, SHAKERS,
                TRANSMISSIBILITY, PROFILES, INSIDE),
        outputs=('reading', 'table'), run=check_feasibility),
    *(_to(module) for module in MODULES),
))
