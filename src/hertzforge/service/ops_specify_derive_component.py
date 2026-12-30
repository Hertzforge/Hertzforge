"""Derive for a Component: a component's own environment, made from the system's and a map.

Map first, then derive. Each field record of each event is taken to the component by the map, by
the step Map to Component is, and is a source of the same event of the component's environment; the
statistics are then taken there, by the operations any environment has. A record that cannot be
mapped is listed with what to do, and the rest go ahead.

Run again, it brings that environment up to date: what is new is added, what rests on something
changed is mapped again in its place, and what a person did there is left and said."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hertzforge.core import component_environment as ce
from hertzforge.core import component_map as cm
from hertzforge.core.brought_in import refuse_waiting
from hertzforge.core.canonical import text
from hertzforge.core.derivation import DerivationRecord, open_findings, resting, stale_in
from hertzforge.core.environment import (
    CHANGED,
    KIND_LABELS,
    ORIGINS,
    Environment,
    content_hash,
    event_hash,
    how_mapped,
    marks_of,
)
from hertzforge.core.event_lineage import _makers
from hertzforge.core.map_history import OF_WAVEFORMS, held_by
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.wording import count_of

from . import acting
from . import ops_specify_mimo as mimo
from . import views as v
from .descriptors import Operation, Param
from .history_at_component import history_at_component
from .ops_environment import _a_persons_to_change, _edited, _events, run_operation
from .ops_specify_map import APPLY, MAP, _lab_table, _map_one, _share_table, made_again
from .ops_specify_redo import bring_up_to_date, out_of_date
from .protocol import ProtocolError, core_refusals, of_param, refused
from .redo import doing_again
from .whole_steps import all_whole

DERIVE = 'project.derive_for_component'

SYSTEM = Param('environment', 'Environment of the system (or a component\'s, to bring it up to date)',
               'enum', options_from='objects:environment')
BY_MAP = Param('map', f'{MAP.label} (blank: a component\'s environment keeps its own)', 'enum',
               default='', options_from=MAP.options_from,
               required_when='the environment is a system\'s')
NAME = Param('name', 'Name (blank: the component and the environment)', 'string', default='')
KEEP = Param('keep', 'Make it (else show it)', 'boolean', default=False)

#: what is done with a record
NEW, AGAIN, STANDS, LEFT, CANNOT = 'Map', 'Map again', 'As it is', 'Left', 'Cannot be mapped'
#: a lab test of the system, which checks a map: nothing is to be done with it
NOT_ONE = 'Not mapped'
#: the rule of the order, as the form says it
_ORDER = ('Map first, then derive: each record is mapped, and the statistics are taken at the '
          'component')
_DIRECT = 'the gauges\' own values: every band is direct'


@dataclass
class _Line:
    """One source of one event of the system: what is done with it, from which `matrix` or time
    history of it, by which route, and why or what to do."""

    event: str
    record: str
    done: str
    matrix: str = ''
    route: str = ''
    why: str = ''
    #: the mapped source there is, by name
    product: str = ''
    #: how much of the record the map carries, how far it is from the lab test, and what that and the rest of its mapping leave to know
    shares: list[dict[str, Any]] = field(default_factory=list)
    against_lab: list[dict[str, Any]] = field(default_factory=list)
    findings: list[Any] = field(default_factory=list)


# ---- what there is ------------------------------------------------------------------------------


def _asked(project: Any, params: Mapping[str, Any]) -> tuple[str, str, str]:
    """(the system's environment, the map, the component's environment there is or '')."""
    system, by = params['environment'], params['map']
    with core_refusals():
        name = text(params['name']).strip()
    rests = project[system].rests_on
    if rests is not None and 'axis' in rests and rests['environment'] in project:
        system = rests['environment']           # one axis of a component's is brought here by it
        rests = project[system].rests_on
    if rests is not None and by in ('', rests['map']['name']):
        own, system, by = system, rests['environment'], rests['map']['name']
        for each in (system, by):
            if each not in project:
                raise refused(f'{own} rests on {each}, which is not in the project: import it '
                              'again under that name, or name another map',
                              detail=of_param('environment', 'map'))
        return system, by, own
    if not by:
        raise refused(f'name the map to the component: {system} is no component\'s environment',
                      detail=of_param('map'))
    held = {called: each.rests_on for called, each in project.items()
            if isinstance(each, Environment) and each.rests_on is not None
            and each.rests_on['environment'] == system and 'axis' not in each.rests_on}
    if name in held:
        return system, by, name
    return system, by, '' if name else next(
        (called for called, each in held.items() if each['map']['name'] == by), '')


def _own_event(project: Any, own: str, event: str) -> dict[str, Any] | None:
    """The event of the component's environment that stands for one of the system's."""
    return next((each for each in (project[own].events if own else ())
                 if (each.get('original') or {}).get('event') == event), None)


def _not_an_agents(project: Any, own: str, event: str) -> str:
    """Why an agent may not change an event of the component's environment, which an issued revision
    rests on; '' where it may, and for a person."""
    try:
        _a_persons_to_change(project, own, event)
    except ProtocolError as error:
        return str(error)
    return ''


def _what_to_do(project: Any, system: str, event: str, source: Mapping[str, Any]) -> str:
    """Why a field record has no matrix to map, and what makes one."""
    name = source['object']
    if name not in project:
        return 'It is not in the project: import it again under that name'
    if changed := ce.changed_matrices(project, system, event, name):
        matrix, derivation, k = changed[-1]
        return (f'{matrix} changed since step {k + 1} of {derivation} made it: do that step again, or '
                'record the change there as a step, and it can be mapped')
    if type(project[name]).__name__ == 'TimeHistory':
        return (f'It has no matrix yet: compute its cross spectra at Reduce, in a derivation of '
                f'{event}')
    return ('It holds no cross spectra, and a map needs them: add its time history, or its matrix, '
            f'to {event}')


def _planned(project: Any, system: str, by: str, own: str, tried: bool = True) -> list[_Line]:
    """What is done with every source of every event, before anything is. `tried` maps each once and
    keeps nothing, so what the table says is what the run does."""
    held: cm.ComponentMap = project[by]
    out = []
    for event in project[system].events:
        there = _own_event(project, own, event['name'])
        mine = ce.mapped_sources(project, own, there) if there else {}
        passed = ce.left_out(project, own, there['name']) if there else set()
        for source in event['sources']:
            record = source['object']
            came = ce.came_to(project, system, event, record, held.inputs) \
                if source['class'] == 'field' and record in project else []
            for each in came or [('', [])]:
                sort = bool(each[0]) and ce.is_history(project[each[0]])
                out.append(_line(project, held, by, own, system, event['name'], source, each,
                                 _taken_out(mine, record, sort, bool(came)), passed,
                                 there['name'] if there else '', tried, event['kind']))
        out += [_Line(event['name'], record, LEFT, product=source['object'],
                      why=f'It is no source of {event["name"]} any more, and {source["object"]} '
                          'stays: take it out with Remove Source if it is not to count')
                for (record, _sort), source in mine.items()]
    return out


def _taken_out(mine: dict[tuple[str, bool], dict[str, Any]], record: str, sort: bool, came: bool
               ) -> dict[str, Any] | None:
    """The product there is of a record, as a history or as a matrix, taken from those left; of
    either sort where the record came to nothing that could be mapped again."""
    return mine.pop((record, sort), None) or (None if came else mine.pop((record, not sort), None))


def _line(project: Any, held: cm.ComponentMap, by: str, own: str, system: str, event: str,
          source: Mapping[str, Any], came: tuple[str, list[str]], mine: Mapping[str, Any] | None,
          passed: set[str], there: str, tried: bool, kind: str) -> _Line:
    record = source['object']
    if source['class'] == 'lab':
        return _Line(event, record, NOT_ONE, why='A lab test checks a map, and is not a field record')
    if source['class'] != 'field':
        kind = {'model': 'A model\'s result is no record',
                'table': 'A table holds no cross spectra'}[source['class']]
        return _Line(event, record, CANNOT, why=f'{kind}, and is not a field record')
    line = _Line(event, record, CANNOT, product=mine['object'] if mine else '')
    line.matrix, missing = came
    if not line.matrix:
        line.why = _what_to_do(project, system, event, source)
        if mine:
            line.done, line.why = LEFT, f'{line.why}. {mine["object"]} stays as it was mapped'
        return line
    against_time = ce.is_history(project[line.matrix])
    if missing:
        line.why = (f'{line.matrix} does not have {first_few(missing)}, which {by} reads: '
                    + ('name a record with every gauge of the region' if against_time else
                       'compute the matrix with every gauge of the region')
                    + ', or make a map from the gauges it has')
    elif mine is None and line.matrix in passed:
        line.done, line.why = LEFT, ('It was mapped, and somebody took it out: name it a source '
                                     'again to use it')
        return line
    elif mine is not None:
        line.route = mine['mapped']['reached'] or _DIRECT
        step = ce.mapped_by(project, own, mine['object'])
        if step is None:
            line.done, line.why = LEFT, (f'{mine["object"]} was changed since it was mapped, by '
                                         'somebody or by a later step, and stays as it is')
            return line
        if (step.read('source'), step.read('map')) == (
                (line.matrix, content_hash(project[line.matrix])), (by, held_hash(project, by))):
            line.done = STANDS
            _as_mapped(step, line)
            return line
        if step.record.frozen:
            line.done, line.why = LEFT, (
                f'{step.derivation} was issued as revision {step.record.revision}: start the next '
                'revision from it, then run this again')
            return line
    if not missing:
        line.done = AGAIN if mine else NEW
        if tried:
            try:
                if against_time:
                    history = history_at_component(project, held, by, line.matrix, kind)
                    line.route, line.shares, line.findings = (
                        history.reached or _DIRECT, history.shares, history.findings)
                else:
                    one = _map_one(project, held, by, line.matrix)
                    line.route, line.shares, line.against_lab, line.findings = (
                        one.reached or _DIRECT, one.shares, one.against_lab, one.findings)
            except (ValueError, ProtocolError) as error:
                line.why = str(error)
    if line.done in (NEW, AGAIN) and not line.why and there:
        why = _not_an_agents(project, own, there)
        if why:
            line.done, line.why = LEFT, why
            return line
    if line.why:
        line.done = CANNOT
        if mine:
            line.done, line.why = LEFT, f'{line.why}. {mine["object"]} stays as it was mapped'
    return line


def held_hash(project: Any, name: str) -> str:
    """The content of a map as a step that reads it records it."""
    return content_hash(project[name])


# ---- what is behind it --------------------------------------------------------------------------


def _behind(project: Any, system: str, lines: Sequence[_Line]) -> list[str]:
    """The open derivations of the system that made a matrix in use which is out of date there."""
    out = []
    for line in lines:
        for called, record, k, _j in _makers(project, system, line.matrix)[-1:]:
            if record.frozen or called in out:
                continue
            life = project[system]
            event = next((each for each in life.events if each['name'] == record.event), None)
            if k in out_of_date(project, record, open_findings(project, record, life, event)) \
                    or life.source_states(project, line.event).get(
                        (line.event, line.record)) == CHANGED or stale_in(project, line.matrix):
                out.append(called)
    return out


def _brought(project: Any, names: Sequence[str]) -> tuple[list[str], list[str]]:
    """(the derivations brought up to date, what is said of each that was not)."""
    ran, left = [], []
    for name in names:
        if acting.agent() is not None:
            left.append(f'{name} is out of date, and bringing it up to date is a person\'s')
            continue
        try:
            bring_up_to_date(project, {'derivation': name, 'keep': True})
        except ProtocolError as error:
            left.append(f'{name} is out of date: {error}')
        else:
            ran.append(name)
    return ran, left


def _map_up_to_date(project: Any, by: str) -> tuple[list[str], list[str]]:
    """(what is said of a map made again, what is said of one that was not and is out of date)."""
    held: cm.ComponentMap = project[by]
    changed = held.changed_since(project)
    if not changed:
        return [], []
    said = f'{first_few(changed)} changed since {by} was made or checked'
    if by in resting(project):
        return [], [(f'{said}, and an issued specification rests on {by}, so it stays as it was '
                     'made: make a map again under another name, and give it here with the name of '
                     'this environment')]
    if acting.agent() is not None and any(each['route'] == 'stated' for each in held.bands):
        return [], [(f'{said}, and a person stated a level in it: a person makes it again. It is '
                     'used as it was made')]
    try:
        with core_refusals():
            made_again(project, by)
    except ProtocolError as error:
        return [], [f'{said}, and it is used as it was made: {error}']
    return [f'{said}, so it was made again with the values it had'], []


# ---- making it ----------------------------------------------------------------------------------


def _carried(chosen: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    """Who chose each of these values at the system, which is who chose them here; the package,
    where nothing says."""
    return {name: {key: chosen[name][key] for key in ('by', 'name', 'approved_by', 'policy')
                   if key in chosen[name]} if name in chosen else 'default' for name in names}


def _started(project: Any, params: Mapping[str, Any], system: str, component: str) -> str:
    """The component's environment, new and empty."""
    held: Environment = project[system]
    return project.new_environment(
        text(params['name']).strip() or f'{component} in {system}',
        f'{component}, {held.title.strip()}' if held.title.strip() else '')


def _events_linked(project: Any, system: str, own: str, along: str = ''
                   ) -> tuple[list[str], list[str]]:
    """Give the component's environment the system's events, each linked: (what was changed, what
    was left), in words. An event somebody changed here keeps what they gave it. `along` is said
    after the name of each, where the environment is for a single axis."""
    done, left = [], []
    values = ('kind', 'duration_s', 'occurrences', 'location')
    for event in project[system].events:
        name, now, there = event['name'], event_hash(event), _own_event(project, own, event['name'])
        by, mine = _carried(event.get('chosen', {}), values), name + along
        if there is None:
            if any(each['name'] == mine for each in project[own].events):
                left.append(f'{own} has an event {mine} of its own, so that of {system} is not '
                            'added: rename one of them')
                continue
            _edited(project, own, 'add_event', mine, *(event[key] for key in values), by=by)
            _edited(project, own, 'link_event', mine, name, now)
            done.append(f'{mine} added')
        elif there['original']['sha256'] != now and (
                why := _not_an_agents(project, own, there['name'])):
            left.append(why)
        elif there['original']['sha256'] != now:
            if event_hash(there) == there['original']['sha256']:
                _edited(project, own, 'edit_event', there['name'],
                        **{key: event[key] for key in values}, by=by)
                done.append(f'{there["name"]} takes its kind, duration and count from {system} as '
                            'they are now')
            else:
                left.append(f'{there["name"]} was changed here, and keeps what it was given: '
                            f'{system} has {event["duration_s"]:g} s, {event["occurrences"]} times')
            _edited(project, own, 'link_event', there['name'], name, now)
    names = {event['name'] for event in project[system].events}
    left += [f'{each["name"]} stands for {each["original"]["event"]}, which {system} does not have '
             'now' for each in project[own].events
             if 'original' in each and each['original']['event'] not in names]
    return done, left


def _named_again(project: Any, own: str) -> None:
    """Tag again the mapped sources a person took out and named again, with what they gave them."""
    for event in list(project[own].events):
        if _not_an_agents(project, own, event['name']):
            continue
        for source in ce.mapped_sources(project, own, event).values():
            if 'mapped' not in project[own]._source(event['name'], source['object']):
                said = source['mapped']
                _edited(project, own, 'map_source', event['name'], source['object'], *(
                    said[key] for key in ('record', 'matrix', 'map', 'reached')),
                    {'sha256': said['sha256'], **said['taken']}, **_of(said))


def _derivation_of(project: Any, own: str, event: str, component: str, op: str = APPLY) -> str:
    """The open derivation of an event that its mapping steps, or those of `op`, are in, started
    where there is none."""
    held = [name for name, each in project.items() if isinstance(each, DerivationRecord)
            and not each.frozen and each.event == event
            and each.aliases.get(each.environment, each.environment) == own]
    return next((name for name in held if any(
        step['operation'] == op for step in project[name].steps)), held[0] if held else '') \
        or project.start_derivation(own, event, f'{event} at {component} Derivation')


def _mapped(project: Any, system: str, by: str, own: str, component: str, line: _Line) -> None:
    """Map one record by a step of the component's event, and name what it made a source of that."""
    there = _own_event(project, own, line.event)
    if there is None:
        return                                  # said of the event
    _placed(project, system, by, own, component, line, there['name'], APPLY, {'map': by})


def _placed(project: Any, system: str, by: str, own: str, component: str, line: _Line, event: str,
            op: str, asked: Mapping[str, Any]) -> None:
    """Run `op` on one record as a step of an event of `own`, in the place of the step that did it
    before, and name what it made a source of that event, tagged with the record it is of."""
    theirs = project[system]._source(line.event, line.record)
    again, k = _derivation_of(project, own, event, component, op), None
    if line.product:
        held = ce.mapped_by(project, own, line.product)
        assert held is not None
        again, k = held.derivation, held.step
    with doing_again(k):
        run_operation(project, op, {'source': line.matrix, **asked, 'derivation': again})
    record: DerivationRecord = project[again]
    made = record.steps[-1 if k is None else k]['produced'][0]['name']
    made = record.aliases.get(made, made)
    values = ce.TAKEN
    if made == line.product:
        source = project[own]._source(event, made)
        if content_hash(project[made]) != source['sha256']:
            project.take_changed_source(own, event, made, 'default')
        taken = source['mapped']['taken']
        if any(theirs.get(key, '') != taken[key] for key in values):
            _weighed(project, own, event, made, theirs, taken)
    else:
        if line.product:                        # an issued revision keeps the one it was made from
            _edited(project, own, 'remove_source', event, line.product)
        predicted = marks_of(project[made])['predicted'] or project.rests_on_mapping(made)
        label = '' if getattr(project[made], 'source', None) else theirs.get('label') or ''
        project.add_source(
            own, event, made, 'model' if predicted else 'field', theirs['weight'],
            theirs['uncertainty_db'],
            {'class': 'default', **_carried(theirs.get('chosen', {}), (*values, 'label'))},
            theirs.get('unit', ''), next((said for said, each in ORIGINS.items() if each == label), ''))
    _edited(project, own, 'map_source', event, made, line.record, line.matrix, by,
            project[by].reached(*_ends(project, made)) if op == APPLY else how_mapped(project[made]), {
                'sha256': content_hash(project[line.record]), **{
                    key: theirs.get(key, '') for key in values}},
            **({} if op == APPLY else _of({'of': ce._system_record(theirs)})))


def _of(said: Mapping[str, Any]) -> dict[str, str]:
    """The system's record behind a source of one axis, where there is one to say."""
    return {'of': said['of']} if said.get('of') else {}


def _ends(project: Any, made: str) -> tuple[float, float]:
    """The highest and the lowest line of what was mapped."""
    if ce.is_history(project[made]):
        low, high = held_by(project[made]) or (0.0, float(project[made].sample_rate) / 2.0)
        return high, low
    f = project[made].abscissa
    return float(f[-1]), float(f[0])


def _weighed(project: Any, own: str, event: str, made: str, theirs: Mapping[str, Any],
             taken: Mapping[str, Any]) -> None:
    """Give a mapped source the weight, adder and unit its record has now, unless somebody gave it
    others here."""
    source = project[own]._source(event, made)
    if all(source.get(key, '') == taken[key] for key in ce.TAKEN):
        _edited(project, own, 'weigh_source', event, made, theirs['weight'],
                theirs['uncertainty_db'], theirs.get('unit', ''),
                _carried(theirs.get('chosen', {}), ce.TAKEN))


def _weights_kept(project: Any, own: str, system: str) -> list[str]:
    """Each mapped source whose weight, adder or unit is another than its record's, in words."""
    out = []
    for event in project[own].events:
        listed = {} if 'original' not in event else {
            source['object']: source for each in project[system].events
            if each['name'] == event['original']['event'] for source in each['sources']}
        for source in event['sources']:
            theirs = listed.get((source.get('mapped') or {}).get('record'))
            if theirs and any(source.get(key, '') != theirs.get(key, '') for key in ce.TAKEN):
                out.append(f'{source["object"]} keeps the weight, adder and unit it was given '
                           f'here: weight {source["weight"]:g} and {source["uncertainty_db"]:g} dB, '
                           f'where {system} has {theirs["weight"]:g} and '
                           f'{theirs["uncertainty_db"]:g} dB')
    return out


def _said_only(project: Any, own: str, system: str, lines: Sequence[_Line]) -> None:
    """Take what the system's events say now of the records that stand as they were mapped."""
    for line in lines:
        there = _own_event(project, own, line.event)
        if line.done != STANDS or there is None or _not_an_agents(project, own, there['name']):
            continue
        theirs, mine = project[system]._source(line.event, line.record), project[own]._source(
            there['name'], line.product)
        said, values = mine['mapped'], ce.TAKEN
        now = {key: theirs.get(key, '') for key in values}
        if now != said['taken']:
            _weighed(project, own, there['name'], line.product, theirs, said['taken'])
        digits = content_hash(project[line.record])
        if now != said['taken'] or digits != said['sha256']:
            _edited(project, own, 'map_source', there['name'], line.product, line.record,
                    line.matrix, said['map'], said['reached'], {'sha256': digits, **now},
                    **_of(said))


def _later(project: Any, own: str) -> list[str]:
    """The open derivations of the component's environment with a step that is out of date."""
    out, life = [], project[own]
    for name, record in project.items():
        if isinstance(record, DerivationRecord) and not record.frozen \
                and record.aliases.get(record.environment, record.environment) == own:
            event = next((each for each in life.events if each['name'] == record.event), None)
            if out_of_date(project, record, open_findings(project, record, life, event)):
                out.append(name)
    return out


def _as_mapped(step: ce.MappedBy, line: _Line) -> None:
    """What the step that mapped a record that stands holds of it."""
    held = next((each for each in step.record.steps[step.step]['quality']
                 if each.get('record') == line.matrix), {})
    line.shares = list(held.get('share_of_the_field') or ())
    line.against_lab = list(held.get('against_the_lab_test') or ())
    line.findings = [*(SpecifyFinding.from_dict(each) for each in held.get('findings', ())
                       if each['kind'] in OF_WAVEFORMS),
                     *cm.share_findings(line.matrix, line.shares),
                     *cm.lab_findings(line.matrix, line.against_lab)]


# ---- how it is shown ----------------------------------------------------------------------------


def _table(lines: Sequence[_Line]) -> dict:
    return v.table('Records', ('Event', 'Record', 'What Is Done', 'Read From', 'Route',
                               'Why, or What to Do'),
                   [[each.event, each.record, each.done, each.matrix, each.route, each.why]
                    for each in lines])


def _of_records(lines: Sequence[_Line]) -> list[dict]:
    """How much of each record the map carries, and how far it is from the lab test, once for a matrix
    in several events."""
    return [*_share_table({each.matrix: each.shares for each in lines}),
            *_lab_table({each.matrix: each.against_lab for each in lines})]


def _known(lines: Sequence[_Line]) -> list[Any]:
    """What the mapping of each record leaves to know, once for a matrix in several events."""
    return [found for each in {line.matrix: line for line in lines if line.findings}.values()
            for found in each.findings]


def _counts(lines: Sequence[_Line], made: bool) -> list[dict]:
    # beside the row that names the map
    verb = 'Records mapped' if made else 'Records to map'
    said = {NEW: verb, AGAIN: f'{verb} again'}
    out = [v.row(said.get(done, done), count_of(many, 'record'), None, status)
           for done, status in ((NEW, 'info'), (AGAIN, 'info'), (STANDS, 'info'), (LEFT, 'warn'),
                                (CANNOT, 'warn'))
           if (many := sum(each.done == done for each in lines))]
    return out


def _empty(project: Any, system: str, lines: Sequence[_Line]) -> list[dict]:
    """The events that nothing is mapped for."""
    return [v.row('Made empty', f'{event["name"]}: none of its records can be mapped, and it is '
                  'made with no source', None, 'warn') for event in project[system].events
            if not any(each.event == event['name'] and each.done not in (CANNOT, NOT_ONE) for each in lines)]


def _heading(project: Any, system: str, by: str) -> list[dict]:
    title, component = project[system].title.strip() or system, _component(project, by)
    return [v.row('Rests on', title, None, 'info'), v.row('Component', component, None, 'info'),
            v.row('Map', by, None, 'info'), v.row('Order', _ORDER, None, 'info')]


def _component(project: Any, by: str) -> str:
    return (project[by].read('component') or {'name': 'Component'})['name']


def _shown(project: Any, system: str, by: str, own: str, name: str) -> list[dict]:
    """What it would do, and nothing done."""
    lines = _planned(project, system, by, own)
    _none(lines, system)
    first, behind = [], _behind(project, system, lines)
    changed = project[by].changed_since(project)
    for line in lines:
        if line.done == STANDS and (changed or any(called in behind for called, *_step in _makers(
                project, system, line.matrix)[-1:])):
            line.done = AGAIN
    if changed:
        first.append(f'{by} is made again first: {first_few(changed)} changed since it was made or '
                     'checked, and every record is then mapped again')
    first += [f'{each} is brought up to date first, and what is mapped from it is mapped again'
              for each in behind]
    if own:
        first += [f'{said}' for said in dict.fromkeys(
            f'{event["name"]}: {each}' for event in project[own].events
            for each, _what in ce.since_mapped(project, project[own], event))]
    kinds = [[event['name'], KIND_LABELS[event['kind']], f'{event["duration_s"]:g}',
              str(event['occurrences'])] for event in project[system].events]
    return [v.reading(own or name, [
        v.row('Brings up to date' if own else 'Would make', own or name, None, 'info'),
        *_heading(project, system, by), *_counts(lines, made=False),
        *_empty(project, system, lines), *v.notes(first, 'warn')]), _table(lines), *_of_records(lines),
        v.table('Events', ('Event', 'Kind', 'Duration [s]', 'Occurrences'), kinds),
        *mimo._said(_known(lines), [])]


def _none(lines: Sequence[_Line], system: str) -> None:
    """Refuse where there is no number to give: no record can be mapped."""
    if any(each.done not in (CANNOT, NOT_ONE) for each in lines):
        return
    why = '; '.join(f'{each.event}, {each.record}: {each.why}' for each in lines[:6])
    more = f'; and {count_of(len(lines) - 6, "other")}' if len(lines) > 6 else ''
    raise refused(f'no record of {system} can be mapped. '
                  + (f'{why}{more}' if lines else 'Its events have no sources: add the field '
                     'records first'), detail=of_param('environment'))


def derive_for_component(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.derive_for_component`: the component's own environment, made or brought up to date;
    without `keep`, what that would do."""
    system, by, own = _asked(project, params)
    with core_refusals():
        refuse_waiting(by, project[by])
    component = _component(project, by)
    if not params['keep']:
        with core_refusals():
            return _shown(project, system, by, own,
                          text(params['name']).strip() or f'{component} in {system}')
    done, left = [], []
    if own:
        ran, not_run = _brought(project, _behind(
            project, system, _planned(project, system, by, own, tried=False)))
        done += [f'{each} was brought up to date' for each in ran]
        left += not_run
        for said, into in zip(_map_up_to_date(project, by), (done, left), strict=True):
            into += said
    left += [f'{each}, which {by} was made from or checked with, is out of date itself ({why}): compute '
             'it again, and bring this up to date again'
             for each, why in project[by].out_of_date(project).items()]
    with core_refusals():
        lines = _planned(project, system, by, own)
        _none(lines, system)
        new = not own
        if own:
            _named_again(project, own)
        own = own or _started(project, params, system, component)
        read = project[by].read('component') or {'name': component, 'sha256': ''}
        rests = {'component': {key: read[key] for key in ('name', 'sha256')},
                 'map': {'name': by, 'sha256': held_hash(project, by)}}
        if project[own].rests_on != {'environment': system, **rests}:
            _edited(project, own, 'rest_on', system, rests['component'], rests['map'])
        said, kept = _events_linked(project, system, own)
        done += [] if new else said
        left += kept
        before = {(each.event, each.record) for each in lines if each.done == AGAIN}
        for line in lines:
            if line.done in (NEW, AGAIN):
                _mapped(project, system, by, own, component, line)
        _said_only(project, own, system, lines)
        left += _weights_kept(project, own, system)
    if before:
        ran, not_run = _brought(project, _later(project, own))
        done += [f'the later steps of {each} were run again' for each in ran]
        left += not_run
    rests_on = v.reading(own, [
        v.row('Made' if new else 'Brought up to date', own, None, 'info'),
        *_heading(project, system, by), *_counts(lines, made=True),
        *_empty(project, system, lines),
        *(v.row('Changed', each, None, 'info') for each in done),
        *(v.row('Left', each, None, 'warn') for each in left)])
    return [rests_on, _table(lines), *_of_records(lines), _events(project, own),
            *mimo._said([*project[by].findings(by), *_known(lines)], [])]


OPERATIONS = all_whole((
    Operation(
        id=DERIVE, title='Derive for a Component', workspace='specify',
        summary='A component\'s own environment, made from the system\'s and a map to the component: '
                'the same events, each linked to its original, with each field record taken to the '
                'component. Map first, then derive: each record is mapped and the statistics are '
                'taken at the component. A shock, a sine or a replication is mapped as a time history, '
                'random as a matrix, and random with tones as both. A record with nothing the map '
                'can read is listed with what to do, and the rest go ahead. Run again, it brings that '
                'environment up to date: new records are added, those that rest on something '
                'changed are mapped again, and what a person did there is left and said.',
        params=(SYSTEM, BY_MAP, NAME, KEEP), outputs=('reading', 'table'),
        run=derive_for_component, previews=True, previews_in_place=True, commits='keep',
        edits_when=lambda params: params['keep']),
))
