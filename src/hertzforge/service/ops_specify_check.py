"""What a test needs beside its levels, stated as steps of the derivation: the time on test and the
number of shocks; and taking back an acceptance before the issue. A value of a document is offered
with the clause it is from (`core.mission.MARGINS`)."""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from typing import Any

from hertzforge.core.canonical import choice
from hertzforge.core.derivation import (
    NUMBER_OF_SHOCKS,
    SET_DURATION,
    DerivationRecord,
    _agent_s,
    being_replayed,
    one_finding,
)
from hertzforge.core.environment import Environment, issued_revisions
from hertzforge.core.mission import FREE, MARGINS
from hertzforge.core.ranges import digits, lasting
from hertzforge.core.stroke import amount
from hertzforge.core.tolerance_stated import BANDS, BandStated, bands_stated
from hertzforge.core.wording import count_of, unmarked, when_said

from . import acting, display_units
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .ops_environment import DERIVATION, INSIDE, _edited, as_the_last, step_of
from .protocol import core_refusals, of_param, refused
from .whole_steps import all_whole

WITHDRAW = 'project.withdraw_acceptance'


#: the event's own time in the life
SERVICE = 'service'
_TIMED = {each.name: each for each in MARGINS.values() if each.axis_seconds is not None}
_OPTIONS = (Option(FREE, 'Own value'),
            Option(SERVICE, 'The event\'s time in service, all occurrences'), *(
    Option(each.name, f'{each.family}, {each.purpose}: {lasting(each.axis_seconds or 0.0)} '
                      'each axis')
    for each in _TIMED.values()))


def _retimed(project: Any, params: Resolved, tones: Any, seconds: float) -> str:
    """The tones of a sine specification set to run `seconds`, in place, and what is said of it:
    their time is their own, which a floor's is not. A tone that moves crosses its range once."""
    record = project.get(params['derivation'] or '')
    life = None if record is None else project.get(
        record.aliases.get(record.environment, record.environment))
    spans = [tone.duration() for tone in tones.tones]
    together = all(tone.start_time == tones.tones[0].start_time for tone in tones.tones) and \
        max(spans) - min(spans) <= 1e-6 * max(spans)
    if not together or (isinstance(life, Environment)
                        and life.event(record.event)['kind'] == 'sine'):
        raise refused(f'the time {params["specification"]} runs is its sweep rate and its number '
                      'of sweeps: state them where it is shaped',
                      detail=of_param('specification'))
    moves = any(not all(map(tone.is_dwell, range(len(tone.segment_rate)))) for tone in tones.tones)
    tones.tones = [replace_rate(tone, tone.duration() / seconds) for tone in tones.tones]
    return ' Each tone that moves crosses its range once in that time.' if moves else ''


def replace_rate(tone: Any, factor: float) -> Any:
    """A tone swept `factor` times as fast, and otherwise as it was."""
    from hertzforge.core.sine import SineTone

    return SineTone(tone.name, tone.start_time, tone.frequency, tone.amplitude, tone.segment_type,
                    tone.segment_rate * factor, tone.phase, **tone.limits)


def _parts(project: Any, name: str) -> dict[str, str]:
    """The objects a time on test is of, by what each is: the one picked and, of a mixed
    specification, the other of its floor and its sines, whichever of them was picked."""
    from hertzforge.core.data import Specification
    from hertzforge.io.seeds import sines_of, tones_with

    if not hasattr(project[name], 'tones'):
        with core_refusals():
            sines = sines_of(project, name)
        return {'specification': name, **({} if sines is None else {'tones': sines})}
    floor = next((each for each, obj in project.items() if isinstance(obj, Specification)
                  and tones_with(project, each) == name), None)
    return {'specification': name, **({} if floor is None else {'floor': floor})}


def _as_first_read(project: Any, derivation: str, parts: Mapping[str, str]) -> None:
    """Put tones that a step setting their time swept anew back as that step read them, where nothing
    has changed them since: a time set again is another try at that step (`redo.step_done_again`)."""
    from .ops_specify_redo import before_its_own

    record = project.get(derivation or '')
    if not isinstance(record, DerivationRecord) or record.frozen or not any(
            hasattr(project[each], 'tones') for each in parts.values()):
        return
    names = set(parts.values())
    k = next((k for k in reversed(range(len(record.steps))) if names & {
        record.aliases.get(each['name'], each['name']) for each in record.steps[k]['produced']}), None)
    if k is None or record.steps[k]['operation'] != SET_DURATION or record.steps[k].get('by_hand') \
            or acting.agent() is not None and not _agent_s(record.steps[k]):
        return
    before_its_own(project, record, record.steps[k], k, 'Set Test Duration')


def _in_a_derivation(project: Any, params: Resolved, what: str) -> None:
    """Refuse a value no derivation is named to keep: it is a step of one, and changes no level,
    so with none it would do nothing. A replay runs the step again with none."""
    if params['derivation'] or being_replayed() is not None:
        return
    issued = issued_revisions(project).get(params['specification'])
    raise refused(
        f'{what} is kept by the derivation, and none is named' + (
            '' if issued is None else f'. "{issued["specification"]}", revision {issued["revision"]}, is '
            'issued and stays as it is: start its next revision and set it there'),
        detail=of_param('derivation'))


def set_duration(project: Any, params: Resolved) -> list[dict]:
    """`project.set_test_duration`: how long the test runs at the levels as they are, by a
    document's value or an own one with its reason. No level is changed."""
    name, seconds, reason = (params['specification'], float(params['test_duration']),
                             params['reason'].strip())
    presets = []
    if params['preset'] == FREE:
        if seconds <= 0.0:
            raise refused('type the test duration, or pick a document\'s',
                          detail=of_param('test_duration', 'preset'))
        said = reason or 'Own value'
    elif params['preset'] == SERVICE:
        if not params['derivation']:
            raise refused('the time in service is of an event: name the derivation',
                          detail=of_param('derivation'))
        record = project[params['derivation']]
        life = project.get(record.aliases.get(record.environment, record.environment))
        if not isinstance(life, Environment):
            raise refused(f'the environment of {params["derivation"]} is not in the project')
        with core_refusals():
            event = life.event(record.event)
        whole = float(event['duration_s']) * float(event['occurrences'])
        if seconds not in (0.0, whole):
            raise refused(f'{lasting(seconds)} is not the {lasting(whole)} '
                          f'{record.event} lasts in service; pick Own value to set it',
                          detail=of_param('preset'))
        seconds = whole
        said = (f'The time {record.event} lasts in service, {lasting(event["duration_s"])} '
                f'{event["occurrences"]} time{"s" * (event["occurrences"] != 1)}')
        params = params.unsent('test_duration', seconds)
    else:
        chosen = _TIMED[params['preset']]
        assert chosen.axis_seconds is not None
        if seconds not in (0.0, chosen.axis_seconds):
            raise refused(f'{lasting(seconds)} is not the '
                          f'{lasting(chosen.axis_seconds)} each axis of {chosen.family}, '
                          f'{chosen.purpose}; pick Own value to set it', detail=of_param('preset'))
        seconds = chosen.axis_seconds
        said = f'{chosen.family} {chosen.purpose}, each axis: {chosen.reference}'
        presets.append({'name': chosen.name, 'reference': chosen.reference,
                        'sets': {'test_duration': seconds}})
        params = params.unsent('test_duration', seconds)
    _in_a_derivation(project, params, 'The time on test')
    parts = _parts(project, name)
    _as_first_read(project, params['derivation'], parts)
    with step_of(project, SET_DURATION, params, 'margin_duration',
                 {param: [each] for param, each in parts.items()}) as step:
        # each part by itself is what the step changed of it, and the one picked is first
        step.produced += parts.values()
        step.of = {each: [each] for each in parts.values()}
        step.presets += presets
        moves = ''
        for each in parts.values():
            if hasattr(project[each], 'tones'):
                moves = _retimed(project, params, project[each], seconds)
        beside = parts.get('tones') or parts.get('floor')
        with_it = f' {beside} runs as long.' if beside else ''
        step.note = f'{name} runs {lasting(seconds)} on test.{with_it} {said}.{moves}'
    return [v.reading(name, [
        v.row('Time on test', lasting(seconds), None, 'info'), v.row('From', said, None, 'info'),
        *([v.row('It is the time of', f'{name} and {beside}', None, 'info')] if beside else []),
        v.row('Levels', 'Not changed. Compress Test Time raises them for a shorter test', None,
              'info')])]


def set_shocks(project: Any, params: Resolved) -> list[dict]:
    """`project.set_number_of_shocks`: how many shocks the test gives each axis and direction."""
    name, count = params['specification'], int(params['number_of_shocks'])
    reason = params['reason'].strip()
    _in_a_derivation(project, params, 'The number of shocks')
    with step_of(project, NUMBER_OF_SHOCKS, params, 'margin_duration',
                 {'specification': [name]}) as step:
        step.produced.append(name)
        step.note = (f'{count_of(count, "shock")} {params["each"].replace("_", " ")}.'
                     + (f' {reason}.' if reason else ''))
    return [v.reading(name, [v.row('Number of shocks', step.note, None, 'info')])]


def withdraw(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.withdraw_acceptance`: an acceptance taken back by a person before the issue."""
    agent = acting.agent()
    if agent is not None:
        raise refused(f'withdrawing an acceptance is a person\'s alone; agent "{agent}" may not',
                      'person_only')
    name = params['derivation']
    record: DerivationRecord = project[name]
    if record.frozen:
        raise refused(f'{name} was issued as revision {record.revision}, with its acceptances; '
                      'withdraw it in the next revision')
    _edited(project, name, 'withdraw', params['finding'], params['by'], params['text'],
            accepted_by=params['accepted_by'])
    held = record.history[-1]['acceptance']
    others = list(dict.fromkeys(each['by'] for each in record.acceptances
                                if one_finding(each, held)))
    return [v.reading(name, [
        v.row('Withdrawn', unmarked(held['finding']), None, 'info'),
        v.row('It was accepted by', held['by'], None, 'info'), v.row('Withdrawn by', params['by'], None, 'info'),
        v.row('Now', f'It is still accepted by {", ".join(others)}, so it is not open' if others
              else 'The finding is open again where it still holds', None,
              'warn' if others else 'info')])]


def _who_adds(params: dict[str, Any]) -> Any:
    """Who adds a line or takes one back: an agent is named as itself, whatever it sends."""
    agent = acting.agent()
    return params['by'] if agent is None else choice('agent', agent)


def _added_now(name: str, record: DerivationRecord) -> dict:
    """The lines added to the sheet's list in a derivation, by their numbers."""
    return v.table(f'Added to the Sheet in {name}', ('Line', 'What It Says', 'Kind', 'Added by', 'At'), [
        [str(k + 1), each['text'],
         'Known difference' if each['known_difference'] else 'Assumption',
         f'{"Agent " if each["by"]["by"] == "agent" else ""}{each["by"].get("name", "")}',
         when_said(each['at'])] for k, each in enumerate(record.sheet_lines)])


def list_assumptions(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.sheet_assumptions`: the lines the sheet of a derivation lists under Assumptions and
    Known Differences, as an issue now would keep them, or as its issue kept them. `Records` counts
    the records a finding's line is of. `Number` is that of a line added here, by which it is taken
    back; it is empty for one a finding says, which stays, and one of a derivation this rests on."""
    from hertzforge.core import assumptions
    from hertzforge.core.derivation import ends_of_chain, standing_at_issue
    from hertzforge.project import _ISSUED_KINDS

    name = params['derivation']
    record: DerivationRecord = project[name]
    if record.issued is not None:
        held = record.issued.get('assumptions') or ()
    else:
        life = project.get(record.aliases.get(record.environment, record.environment))
        event = next((each for each in getattr(life, 'events', ())
                      if each['name'] == record.event), None)
        ends = [each.name for each in ends_of_chain(project, record, _ISSUED_KINDS)]
        # of several an issue could take, or none yet, the lines of them all
        of: Any = ends[0] if len(ends) == 1 else None
        held = assumptions.at_issue(project, record, of,
                                    standing_at_issue(project, record, life, event, of))
    own = {' '.join(each['text'].split()): str(k + 1) for k, each in enumerate(record.sheet_lines)}
    lines = sorted(assumptions.once(held),
                   key=lambda each: (bool(each['added']), not each['known_difference']))
    rows = [[each['sheet'], 'Known difference' if each['known_difference'] else 'Assumption',
             '; '.join(dict.fromkeys(
                 ('Agent ' if by['by'] == 'agent' else '') + (by.get('name') or 'not named')
                 for by in (one['by'] for one in each['added']))) or 'Hertzforge',
             '; '.join(when_said(one['at']) for one in each['added']),
             str(len(each['records'])) if each['records'] else '',
             own.get(each['sheet'], '') if each['added'] else ''] for each in lines]
    return [v.table(f'Assumptions and Known Differences of {name}',
                    ('What It Says', 'Kind', 'Said by', 'At', 'Records', 'Number'), rows)]


def _open_for_lines(project: Any, name: str) -> DerivationRecord:
    record: DerivationRecord = project[name]
    if record.frozen:
        raise refused(f'{name} was issued as revision {record.revision}, with the list its sheet '
                      'was signed with; change the list in the next revision')
    return record


def add_assumption(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_assumption`: a line somebody adds to the sheet's Assumptions and Known
    Differences. It settles no finding and holds no issue."""
    name = params['derivation']
    record = _open_for_lines(project, name)
    _edited(project, name, 'add_sheet_line', params['text'], _who_adds(params),
            known_difference=params['kind'] == 'known_difference')
    return [_added_now(name, record)]


def take_back_assumption(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.take_back_assumption`: a line that was added taken off the list again. An agent
    takes back only what an agent added."""
    name = params['derivation']
    record = _open_for_lines(project, name)
    agent = acting.agent()
    if agent is not None:
        with core_refusals():
            held = record.sheet_lines[record._line_at(params['line'])]
        if held['by']['by'] != 'agent':
            raise refused(f'a person added that line to the sheet, and an agent takes back only '
                          f'what an agent added; agent "{agent}" may not. Tell the person: which '
                          'line you would take back and why, and that they do it with Take Back '
                          'Assumption or Known Difference', 'person_only')
    said = _edited(project, name, 'take_back_sheet_line', params['line'], _who_adds(params))
    return [v.reading(name, [v.row('Taken back', said, None, 'info')]), _added_now(name, record)]


SPECIFICATION = Param('specification', 'Specification', 'enum',
                      options_from='objects:specification|sine_sweep_specification')
SHOCK = Param('specification', 'Specification', 'enum',
              options_from='objects:shock_specification|transient_specification')
REASON = Param('reason', 'Reason', 'string', default='')

OPERATIONS = all_whole((
    Operation(
        id=SET_DURATION, title='Set Test Duration', workspace='specify',
        summary='State how long the test runs at these levels, by the time a document asks for '
                'each axis or by your own. The levels do not change: to raise them for a shorter '
                'test, use Compress Test Time.',
        params=(SPECIFICATION, Param('preset', 'From', 'enum', default=FREE, options=_OPTIONS),
                Param('test_duration', 'Test duration', 'number', unit='s', default=0.0,
                      min=0.0, step=10.0, required_when='it is your own value',
                      shown_with=('preset', FREE)),
                REASON, INSIDE),
        outputs=('reading',), run=set_duration, edits=True),
    Operation(
        id=NUMBER_OF_SHOCKS, title='Set Number of Shocks', workspace='specify',
        summary='State how many shocks the test gives, for each axis and direction or in all.',
        params=(SHOCK, Param('number_of_shocks', 'Shocks', 'integer', min=1, step=1),
                Param('each', 'Counted', 'enum', default='each_axis_and_direction', options=(
                    Option('each_axis_and_direction', 'Each axis and direction'),
                    Option('each_axis', 'Each axis'), Option('in_all', 'In all'))),
                REASON, INSIDE),
        outputs=('reading',), run=set_shocks, edits=True),
    Operation(
        id=WITHDRAW, title='Withdraw Acceptance', workspace='specify',
        summary='Take back an acceptance in a derivation that is not issued. The finding is open '
                'again once nobody accepts it, and the record keeps both acts.',
        params=(DERIVATION, Param('finding', 'Finding accepted', 'string'),
                Param('by', 'Withdrawn by', 'string'),
                Param('text', 'Why', 'string', default=''),
                Param('accepted_by', 'Accepted by', 'string', default='')),
        outputs=('reading',), run=withdraw, edits=True),
    Operation(
        id='project.sheet_assumptions', title='Assumptions and Known Differences',
        workspace='specify',
        summary='The lines the specification sheet is signed with under this heading: those the '
                'findings say, with how many records each is of, and those a person or an agent '
                'added.',
        params=(DERIVATION,), outputs=('table',), run=list_assumptions),
    Operation(
        id='project.add_assumption', title='Add Assumption or Known Difference',
        workspace='specify',
        summary='Add a line of your own to the list the specification sheet is signed with, beside '
                'those the findings say themselves. The sheet marks it as added, with who added it. '
                'It settles no finding and holds no issue.',
        params=(DERIVATION, Param('text', 'Line, one sentence', 'string'),
                Param('kind', 'It is', 'enum', default='assumption', options=(
                    Option('assumption', 'An assumption'),
                    Option('known_difference', 'A known difference'))),
                Param('by', 'Added by', 'string', default='', required_when='a person adds it')),
        outputs=('table',), run=add_assumption, edits=True),
    Operation(
        id='project.take_back_assumption', title='Take Back Assumption or Known Difference',
        workspace='specify',
        summary='Take a line that was added off the list of a derivation that is not issued. The '
                'record keeps both acts. What the findings say themselves stays on the list.',
        params=(DERIVATION, Param('line', 'Line, by its number or its words', 'string'),
                Param('by', 'Taken back by', 'string', default='',
                      required_when='a person takes it back')),
        outputs=('reading', 'table'), run=take_back_assumption, edits=True),
))


# ---- what issuing asks ----------------------------------------------------------------------


def in_force(life: Environment, event: str) -> list[dict[str, Any]]:
    """The specifications issued for an event, each the entry of its revisions."""
    return [each for each in life.specifications if each['event'] == event]


def tolerance_rows(project: Any, record: DerivationRecord) -> list[list[str]]:
    """The alarm and the abort of each specification the derivation ends in, a row a band: its
    ends about the level and who chose them."""
    from hertzforge.core.derivation import ends_of_chain
    from hertzforge.project import _ISSUED_KINDS

    return [[each.name, band.band, _ends_said(band), 'Default' if band.by == 'default' else
             'A source' if band.by == 'source' else band.name or band.by.capitalize()]
            for each in ends_of_chain(project, record, _ISSUED_KINDS)
            for band in bands_stated(project, record.steps, each.name)]


def _ends_said(band: BandStated) -> str:
    """'±3 dB', or each end by itself, one that is not the same at every line by its range."""
    def end(sign: str, at: tuple[float, float]) -> str:
        low, high = sorted((digits(abs(at[0])), digits(abs(at[1]))), key=float)
        return f'{sign}{low}' + (f' to {high}' if high != low else '') + ' dB'

    down, up = band.below_db, band.above_db
    if down and up and (same := end('±', up)) == end('±', down) and ' to ' not in same:
        return same
    return ', '.join([*([end('+', up)] if up else []), *([end('−', down)] if down else [])])


def usual_bands(project: Any, name: str) -> dict[str, str]:
    """What the plot says beside the alarm and the abort of a specification a derivation made, by
    the start of the names of their limits, where nobody chose them: 'usual ±3 dB, which nobody
    chose'."""
    if name not in project:
        return {}
    for record in project.values():
        if not isinstance(record, DerivationRecord):
            continue
        # by the name the steps have, for one the project has under another since it was issued
        own = next((old for old, new in record.aliases.items() if new == name), name)
        if not any(own == made['name'] for step in record.steps for made in step['produced']):
            continue
        return {start: f'usual {_ends_said(each)}, which nobody chose'
                for each in bands_stated({**project, own: project[name]}, record.steps, own)
                if each.by == 'default' for start, band in BANDS.items() if band == each.band}
    return {}


def tolerance_unstated(project: Any, record: DerivationRecord, name: str) -> str:
    """That nobody chose a band of the specification, with what it is; '' where each is chosen."""
    held = [each for each in bands_stated(project, record.steps, name) if each.by == 'default']
    return '' if not held else (
        f'Nobody chose its tolerance: {", ".join(f"{each.band.lower()} {_ends_said(each)}" for each in held)}'
        f' {"is" if len(held) == 1 else "are"} the project\'s own default. Set Tolerance changes '
        f'{"it" if len(held) == 1 else "them"}')


def first_name(environment: str, event: str) -> str:
    """The name a first issue is offered: the environment's and the event's, the event's only where
    the environment's does not end with it already."""
    said, last = environment.casefold().split(), event.casefold().split()
    return environment if last and said[-len(last):] == last else f'{environment} {event}'


def asks(project: Any, record: DerivationRecord, life: Environment | None, looks: int
         ) -> list[list[str]]:
    """What the Issue form opens with, a row a field: its param, its value and why."""
    from hertzforge.core.derivation import ends_of_chain
    from hertzforge.project import _ISSUED_KINDS

    if record.frozen or life is None:
        return []
    ends = [each.name for each in ends_of_chain(project, record, _ISSUED_KINDS)]
    entry = life.entry_of(record.supersedes)
    held = [] if entry is not None else in_force(life, record.event)
    of = record.aliases.get(record.environment, record.environment)
    named = entry['name'] if entry is not None else first_name(of, record.event)
    taken = {each['name'] for each in life.specifications}
    name, n = named, 1
    while entry is None and name in taken:
        n += 1
        name = f'{named} {n}'
    return [['specification', ends[0] if len(ends) == 1 else '',
             tolerance_unstated(project, record, ends[0]) if len(ends) == 1
             else 'The derivation ends in ' + (
                 '; '.join(ends) if ends else 'no specification yet')],
            ['name', name, 'It is the next revision and keeps its name' if entry else ''],
            ['revises', '', '; '.join(f'{each["name"]} revision {each["revisions"][-1]["revision"]}'
                                      for each in held)],
            ['with_open', '', f'{looks} finding{"s" * (looks != 1)} to look at '
                              f'{"is" if looks == 1 else "are"} open' if looks else ''],
            ['unchanged', '', f'Nothing was changed since {same}' if (
                same := as_the_last(project, record)) else '']]


def unchecked(record: DerivationRecord) -> bool:
    """Whether an issued record was issued with no check of what it issued."""
    return any(each['kind'] == 'no_check' for each in (record.issued or {}).get('findings') or ())


def _overall(spec: Any, sines: Any = None) -> str:
    """The rms of a random specification in the units shown: one where every channel has the same,
    else each with the channels that have it, in the unit of its own quantity; of all of a mixed
    one with its `sines`."""
    from hertzforge.core.data import autospectrum
    from hertzforge.core.mixed_mode import MixedSpecification

    held = MixedSpecification(spec, sines)
    levels: dict[str, list[str]] = {}
    for k in range(spec.num_records):
        if autospectrum(spec, k):
            dof = str(spec.response_dof[k])
            rms = held.reference_rms(dof)['floor' if sines is None else 'total']
            levels.setdefault('zero, so not controlled' if rms == 0 else amount(
                rms, str(spec.ordinate_dim[k]).removesuffix('**2/frequency'),
                display_units.words_system()) + ' rms', []).append(dof)
    if len(levels) == 1:
        return next(iter(levels))
    return '; '.join(f'{", ".join(dofs)}: {level}' for level, dofs in levels.items())


def to_issue(project: Any, record: DerivationRecord, life: Environment | None) -> list[list[str]]:
    """What pressing Issue makes, a row for each specification the derivation ends in: the
    specification, the name and revision it gets, its overall level, how long it runs, and what
    it changes against the revision in force. None of an issued record."""
    from hertzforge.core.data import Specification, TransientSpecification
    from hertzforge.core.derivation import (
        ends_of_chain,
        next_revision,
    )
    from hertzforge.project import _ISSUED_KINDS
    from hertzforge.report.derivation import time_on_test
    from hertzforge.report.revision_change import change_between, change_since

    if record.frozen or life is None:
        return []
    name = next((value for param, value, _said in asks(project, record, life, 0)
                 if param == 'name'), '')
    entry = life.entry_of(record.supersedes)
    revision = next_revision(None if entry is None else entry['revisions'][-1]['revision'])
    in_place = None if entry is None else project.get(entry['revisions'][-1]['record'])
    rows = []
    for end in ends_of_chain(project, record, _ISSUED_KINDS):
        spec = project[end.name]
        own = next((name for name in (*record.aliases, end.name)
                    if record.aliases.get(name, name) == end.name), end.name)
        level = ''
        if isinstance(spec, Specification):
            with contextlib.suppress(ValueError):
                level = _overall(spec)
                sines = [record.aliases.get(each['name'], each['name'])
                         for each in record.sines_with(own)]
                if len(sines) == 1 and sines[0] in project:
                    level = (f'{level} for the floor, '
                             f'{_overall(spec, project[sines[0]])} with its tones')
        lasts = time_on_test(record, own)
        # a waveform is played as long as it is
        waveform = isinstance(spec, TransientSpecification)
        if lasts is None and waveform:
            lasts = float(spec.abscissa[-1] - spec.abscissa[0])
        change = change_between(project, in_place, record, own) if isinstance(
            in_place, DerivationRecord) else change_since(project, record, own)
        rows.append([end.name, name, revision, level,
                     'Not stated' if lasts is None else
                     lasting(lasts) + ', the length of the waveform' * waveform,
                     '' if change is None else f'Against revision {change["before"]}: '
                                               f'{change["words"]}'])
    return rows
