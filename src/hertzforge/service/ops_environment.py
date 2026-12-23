"""A service life and what is derived from it: the operations on an `Environment`'s events and
sources, on the record of a derivation (`core.derivation`), and on issuing it.

An operation that is a step of a derivation runs inside `step_of`, which writes the step to the
record named: the operation, its params, who chose each, and the hashes of what it read and made.
`run_operation` runs one by name, which is how a record is replayed."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from hertzforge.core.derivation import STAGES, DerivationRecord, choice, plain, replay
from hertzforge.core.environment import CHANGED, CLASSES, KINDS, MISSING, content_hash
from hertzforge.core.fingerprint import DIFFERS, IDENTICAL, TOLERANCE

from . import acting
from . import views as v
from .descriptors import Operation, Option, Param, Resolved
from .protocol import bad_request, core_refusals, refused

ENVIRONMENT = Param('environment', 'Environment', 'enum', options_from='objects:environment')
DERIVATION = Param('derivation', 'Derivation', 'enum', options_from='objects:derivation_record')
#: the derivation an operation is a step of, or '' for one run on its own
INSIDE = Param('derivation', 'Step of', 'enum', options_from='objects:derivation_record',
               default='')
EVENT = Param('event', 'Event', 'string')
DURATION = Param('duration_s', 'Duration, each time', 'number', unit='s', min=0.0)
#: what a derivation can start from
SOURCE = Param('source', 'Source', 'enum',
               options_from='objects:psd|srs|time_history|sine_level_set|specification|'
                            'shock_specification|transient_specification|'
                            'sine_sweep_specification')
SPECIFICATION = Param('specification', 'Specification', 'enum', default='',
                      options_from='objects:specification|shock_specification|'
                                   'transient_specification|sine_sweep_specification')

KIND_LABELS = {'random': 'Random', 'random_and_tones': 'Random and tones', 'shock': 'Shock',
               'replication': 'Replication'}
STAGE_LABELS = {'sources': 'Sources', 'screen': 'Screen', 'reduce': 'Reduce',
                'combine': 'Combine', 'shape': 'Shape', 'margin_duration': 'Margin and duration',
                'check_issue': 'Check and issue'}
KIND_OPTIONS = tuple(Option(kind, KIND_LABELS[kind]) for kind in KINDS)

#: what a replay says of a step, as a table shows it
STATUS = {'identical': 'Identical', 'within_tolerance': 'Same within tolerance',
          'differs': 'Differs', 'not_compared': 'Nothing to compare', 'failed': 'Failed',
          'not_run': 'Not run'}

LABELS = {'SIM': 'simulated', 'HARDWARE': 'measured'}


def label_words(label: str | None) -> str:
    """A source's label in words: 'simulated', 'measured', or that it is not known."""
    return LABELS.get(label or '', label or 'not stated')


# ---- the record's side of an operation -----------------------------------------------------


def _operation(op_id: str) -> Operation:
    from .server import OPERATIONS

    for op in OPERATIONS:
        if op.id == op_id:
            return op
    raise KeyError(op_id)


def chosen_by(params: Iterable[str], given: Collection[str]) -> dict[str, dict[str, Any]]:
    """Who chose each of these params, by name: whoever asked for the operation, a person or the
    agent by name, for one the request sent (`given`), its default's own value included, and
    `default` for one it left out. A form that sends every field says a person chose every one."""
    agent = acting.agent()
    who = choice('person') if agent is None else choice('agent', agent)
    return {name: who if name in given else choice('default') for name in params}


class Step:
    """A step being made: the operation adds the names of what it `produced`, a `note`, the
    `references` it rests on, the `quality` of the records it read, each entry naming its
    `record`, and the named `presets` it used (`DerivationRecord.append_step` gives the keys of
    both)."""

    def __init__(self) -> None:
        self.produced: list[str] = []
        self.note: str = ''
        self.references: list[str] = []
        self.quality: list[dict[str, Any]] = []
        self.presets: list[dict[str, Any]] = []


@contextmanager
def step_of(project: Any, op_id: str, params: Mapping[str, Any], stage: str,
            reads: Mapping[str, Sequence[str]]) -> Iterator[Step]:
    """Run the body of an operation as a step of the derivation its `derivation` param names,
    and record it when it succeeds; with none named, just run it.

    `params` are the operation's params as `Operation.resolve` gave them, which say what the
    request sent (`Resolved.given`), and `reads` the objects it reads, by the param
    that names them. They are hashed before the body runs, and an issued derivation is refused
    before it, so a refused step leaves nothing behind."""
    step = Step()
    name = params.get('derivation') or ''
    if not name:
        yield step
        return
    if not isinstance(params, Resolved):
        raise TypeError('a step is recorded from the params `Operation.resolve` gives, which say '
                        'what was sent; a plain mapping does not')
    record = project[name]
    if record.frozen:
        raise refused(f'{name} was issued as revision {record.revision} and takes no more '
                      'steps; start the next revision from it')
    read = [{'name': each, 'sha256': content_hash(project[each]), 'param': param,
             'label': getattr(project[each], 'source', None)}
            for param, names in reads.items() for each in names]
    yield step
    # the record is not a param of the step: a replay runs the operation outside one
    held = {key: value for key, value in params.items() if key != 'derivation'}
    # said only where there is one, so a step without reads as it did in the journal
    said = {key: plain(value) for key, value in (('quality', step.quality),
                                                 ('presets', step.presets)) if value}
    with core_refusals():
        project.append_step(name, stage, op_id, held, chosen_by(held, params.given), read,
                            step.produced, step.note, step.references, **said)


def run_operation(project: Any, op_id: str, params: Mapping[str, Any]) -> list[dict]:
    """Run an operation by its id on `project`, its missing params their defaults: how a
    replay runs a step. KeyError for an id nothing serves.

    An operation that writes a file, or is a person's alone, is refused, as are this module's
    own: a record says what was computed, and replaying one computes and does nothing else. For
    an agent its params may name only the files an agent's request may."""
    from . import agent_levels, agent_paths, projects

    op = _operation(op_id)
    level = agent_levels.OPERATIONS.get(op_id)
    if level is None or level > agent_levels.PLAN or op in OPERATIONS:
        raise refused(f'{op_id} is not run by a replay, which only computes')
    if acting.agent() is not None:
        agent_paths.check('op.run', {'op': op_id, 'params': params})
    values = op.resolve(params, objects={name: projects.kind_of(obj)
                                         for name, obj in project.items()},
                        verbs={name: projects.verbs_of(project, name) for name in project})
    return op.run(project, values)


# ---- the environment ------------------------------------------------------------------------


def _edited(project: Any, name: str, method: str, *args: Any, **kwargs: Any) -> Any:
    """Call an environment's or a record's own method, in the journal as a script would call
    it."""
    with core_refusals():
        out = getattr(project[name], method)(*args, **kwargs)
    project.record_call(name, method, *args, **kwargs)
    return out


def _events(project: Any, name: str) -> dict[str, Any]:
    life = project[name]
    states = life.source_states(project)
    rows = []
    for event, plan in zip(life.events, life.plan(), strict=True):
        moved = [f'{source["object"]} {states[event["name"], source["object"]]}'
                 for source in event['sources']
                 if states[event['name'], source['object']] in (CHANGED, MISSING)]
        rows.append([event['name'], KIND_LABELS[event['kind']], f'{event["duration_s"]:g}',
                     f'{event["occurrences"]}', f'{plan["total_s"]:g}', event['location'],
                     ', '.join(f'{s["object"]} ({s["class"]}, {label_words(s["label"])})'
                               for s in event['sources']),
                     '; '.join(moved)])
    return v.table(f'Events of {name}',
                   ('Event', 'Kind', 'Duration [s]', 'Occurrences', 'Total [s]', 'Location',
                    'Sources', 'Since added'), rows)


def create_environment(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.new_environment`: an empty service life."""
    if not params['name'].strip():
        raise bad_request('an environment needs a name')
    added = project.new_environment(params['name'].strip(), params['title'], params['notes'])
    return [_events(project, added)]


def add_event(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_environment_event`."""
    _edited(project, params['environment'], 'add_event', params['event'], params['kind'],
            params['duration_s'], params['occurrences'], params['location'])
    return [_events(project, params['environment'])]


def edit_event(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.edit_environment_event`: what is left at its default stays as it is."""
    change: dict[str, Any] = {}
    if params['new_name'].strip():
        change['new_name'] = params['new_name'].strip()
    if params['kind']:
        change['kind'] = params['kind']
    for key in ('duration_s', 'occurrences'):
        if params[key] > 0:
            change[key] = params[key]
    if params['clear_location']:
        change['location'] = ''
    elif params['location'].strip():
        change['location'] = params['location']
    if not change:
        raise refused('nothing was given to change')
    _edited(project, params['environment'], 'edit_event', params['event'], **change)
    return [_events(project, params['environment'])]


def remove_event(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.remove_environment_event`."""
    _edited(project, params['environment'], 'remove_event', params['event'])
    return [_events(project, params['environment'])]


def add_source(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_environment_source`: the label and the content hash are read from the object."""
    with core_refusals():
        project.add_source(params['environment'], params['event'], params['source'],
                           params['source_class'], params['weight'], params['uncertainty_db'])
    return [_events(project, params['environment'])]


def remove_source(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.remove_environment_source`: the object itself stays in the project."""
    _edited(project, params['environment'], 'remove_source', params['event'], params['name'])
    return [_events(project, params['environment'])]


def plan(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.plan_specifications`: what the environment will issue, a row per event, and
    what it has issued, a row per revision, with whether the specification is still as issued."""
    name = params['environment']
    life = project[name]
    coming = [[each['event'], KINDS[each['kind']][0].upper() + KINDS[each['kind']][1:],
               f'{each["total_s"]:g}', str(each['sources']),
               ', '.join(f'{spec} revision {revision}' for spec, revision in each['issued']),
               each['needs']] for each in life.plan()]
    issued = []
    for each in life.specifications:
        for revision in each['revisions']:
            held = project.get(revision['specification'])
            issued.append([each['name'], each['event'], revision['revision'],
                           revision['specification'], revision['record'], revision['by'],
                           revision['at'],
                           'Gone' if held is None else 'As issued'
                           if content_hash(held) == revision['sha256'] else 'Changed since'])
    return [v.table(f'{name} will issue', ('Event', 'Specified as', 'Total [s]', 'Sources',
                                           'Issued', 'Needs'), coming),
            v.table(f'Issued from {name}', ('Specification', 'Event', 'Revision', 'Object',
                                            'Derivation', 'Issued by', 'At', 'Now'), issued)]


# ---- the derivation -------------------------------------------------------------------------


def _who(chosen: Mapping[str, Any]) -> str:
    said = chosen['by'] + (f' {chosen["name"]}' if chosen.get('name') else '')
    return said + (f', approved by {chosen["approved_by"]}' if chosen.get('approved_by') else '')


def _steps(name: str, record: DerivationRecord) -> dict[str, Any]:
    rows = [[str(k + 1), STAGE_LABELS[step['stage']], step['operation'],
             ', '.join(entry['name'] for entry in step['reads']),
             ', '.join(entry['name'] for entry in step['produced']),
             ', '.join(f'{param} ({_who(chosen)})' for param, chosen in step['chosen'].items()
                       if chosen['by'] != 'default'), step['note']]
            for k, step in enumerate(record.steps)]
    return v.table(f'{name}, {record.describe()}',
                   ('Step', 'Stage', 'Operation', 'Read', 'Made', 'Chosen', 'Note'), rows)


def start_derivation(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.start_derivation`: an open record for an event, or for the next revision of
    one issued from it."""
    with core_refusals():
        added = project.start_derivation(params['environment'], params['event'],
                                         params['name'].strip() or None,
                                         params['revises'] or None, params['steps_kept'])
    return [_steps(added, project[added])]


def _json(text: str, what: str) -> dict[str, Any]:
    try:
        held = json.loads(text or '{}')
    except json.JSONDecodeError as error:
        raise bad_request(f'{what} is JSON: {error}') from None
    if not isinstance(held, dict):
        raise bad_request(f'{what} is a JSON object')
    return held


def _named(project: Any, text: str) -> list[str]:
    names = [line.strip() for line in text.split('\n') if line.strip()]
    for name in names:
        if name not in project:
            raise refused(f'the project has no object {name!r}')
    return names


def append_step(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_derivation_step`: a step recorded by hand, for work no operation recorded
    itself.

    What `chosen` leaves out was chosen by whoever records the step. An agent may say a value is a default
    or its own, never that a person chose it or approved it."""
    given = _json(params['params'], 'params')
    said = _json(params['chosen'], 'chosen')
    agent = acting.agent()
    if agent is not None:
        for name, by in said.items():
            by = {'by': by} if isinstance(by, str) else by
            if not isinstance(by, dict) or by.get('by') not in ('agent', 'default') \
                    or by.get('approved_by') or by.get('name') not in (None, agent):
                raise refused(f'agent "{agent}" may not say who else chose {name}: a value it '
                              'sends is its own choice or a default', 'person_only')
            said[name] = choice('agent', agent) if by['by'] == 'agent' else choice('default')
    with core_refusals():
        try:
            project.append_step(params['derivation'], params['stage'], params['operation'], given,
                                {**chosen_by(given, given), **said},
                                _named(project, params['reads']),
                                _named(project, params['produced']), params['note'])
        except TypeError as error:
            raise bad_request(str(error)) from None
    return [_steps(params['derivation'], project[params['derivation']])]


def issue(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.issue_derivation`: freeze the record as the next revision and list the specification
    under its environment. A person's act: an agent is refused here as well as by its level."""
    agent = acting.agent()
    if agent is not None:
        raise refused(f'issuing a revision is a person\'s alone; agent "{agent}" may not',
                      'person_only')
    name, by = params['derivation'], params['by'].strip()
    record = project[name]
    waiting = record.unapproved()
    if waiting and not params['approve_agent']:
        raise refused('an agent chose ' + ', '.join(
            f'{param} in step {k + 1}' for k, param in waiting)
            + '; look at each, and approve them to issue')
    with core_refusals():
        project.issue_derivation(name, by, params['specification'] or None,
                                 approve_agent=params['approve_agent'])
    return [_steps(name, project[name]), *plan(project, {'environment': record.environment})]


def accept(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.accept_derivation_finding`: a person accepts a finding or a condition by name, in
    their own words, in the record. A person's act, as issuing is: an agent is refused here as
    well as by its level."""
    agent = acting.agent()
    if agent is not None:
        raise refused(f'accepting a finding is a person\'s alone; agent "{agent}" may not',
                      'person_only')
    name = params['derivation']
    _edited(project, name, 'accept', params['finding'], params['by'], params['text'])
    record = project[name]
    rows = [[each['finding'], each['by'], each['at'], each['text']]
            for each in record.acceptances]
    return [v.table(f'Accepted in {name}, {record.describe()}',
                    ('Finding', 'Accepted by', 'At', 'In their words'), rows)]


def replay_record(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.replay_derivation`: the recorded operations run again on copies, and
    whether each gave what was recorded: to the bit, within the tolerance, or not. Nothing in
    the project changes."""
    name = params['derivation']
    record = project[name]
    with core_refusals():
        said = replay(project, record, tolerance=params['tolerance'])
    result = ('Every step gave what was recorded, to the bit' if said['identical'] else
              f'Every step gave what was recorded within {said["tolerance"]:.3g}, relative'
              if said['matches'] else 'It does not give what was recorded')
    rows = [v.row('Result', result, None, 'pass' if said['matches'] else 'warn')]
    if not record.intact:
        rows.append(v.row('Record', 'It was changed after it was issued', None, 'warn'))
    versions = sorted({step['software'] for step in record.steps} - {said['software']})
    if versions:
        rows.append(v.row('Version', f'Recorded with {", ".join(versions)} and run with '
                                     f'{said["software"]}', None, 'info'))
    inputs = [[each['name'], 'Gone' if each['found'] is None else 'As recorded'
               if each['verdict'] == IDENTICAL else 'Changed' if each['verdict'] == DIFFERS
               else f'Same within {each["tolerance"]:.3g}', _largest([each]),
               each['recorded'], each['found'] or ''] for each in said['inputs']]
    steps = [[str(each['step'] + 1), STAGE_LABELS[each['stage']], each['operation'],
              STATUS[each['status']], _largest(each['produced']), each['why'],
              ', '.join(made['name'] for made in each['produced']
                        if made['verdict'] == DIFFERS)]
             for each in said['steps']]
    return [v.reading(f'{name} run again', rows),
            v.table('Inputs', ('Object', 'Now', 'Largest relative difference',
                               'Recorded SHA-256', 'SHA-256 now'), inputs),
            v.table('Steps', ('Step', 'Stage', 'Operation', 'Result',
                              'Largest relative difference', 'Why', 'Not as recorded'), steps)]


def _largest(compared: Sequence[Mapping[str, Any]]) -> str:
    """The largest relative difference of these comparisons; blank when one of them has no
    number to state."""
    found = [each['difference'] for each in compared]
    return f'{max(found):.3g}' if found and None not in found else ''


OPERATIONS = (
    Operation(
        id='project.new_environment', title='Create Environment', workspace='specify',
        summary='An empty service life, to hold the events an article sees, their sources '
                'and the specifications issued from them.',
        params=(Param('name', 'Name', 'string', default='Environment'),
                Param('title', 'Title', 'string', default=''),
                Param('notes', 'Notes', 'string', default='')),
        outputs=('table',), run=create_environment),
    Operation(
        id='project.add_environment_event', title='Add Event', workspace='specify',
        summary='Add an event to a service life: its kind, how long it lasts each time, how '
                'many times it happens, and the location or zone it applies to.',
        params=(ENVIRONMENT, EVENT, Param('kind', 'Kind', 'enum', options=KIND_OPTIONS),
                DURATION,
                Param('occurrences', 'Occurrences', 'integer', default=1, min=1, step=1),
                Param('location', 'Location or zone', 'string', default='')),
        outputs=('table',), run=add_event, edits=True),
    Operation(
        id='project.edit_environment_event', title='Edit Event', workspace='specify',
        summary='Change an event of a service life. A blank text, "Unchanged" or a 0 leaves '
                'that part as it is.',
        params=(ENVIRONMENT, EVENT, Param('new_name', 'New name', 'string', default=''),
                Param('kind', 'Kind', 'enum', default='',
                      options=(Option('', 'Unchanged'), *KIND_OPTIONS)),
                Param('duration_s', 'Duration, each time', 'number', unit='s', default=0.0,
                      min=0.0),
                Param('occurrences', 'Occurrences', 'integer', default=0, min=0, step=1),
                Param('location', 'Location or zone', 'string', default=''),
                Param('clear_location', 'No location', 'boolean', default=False)),
        outputs=('table',), run=edit_event, edits=True),
    Operation(
        id='project.remove_environment_event', title='Remove Event', workspace='specify',
        summary='Take an event out of a service life. One a specification was issued from '
                'stays.',
        params=(ENVIRONMENT, EVENT), outputs=('table',), run=remove_event, edits=True),
    Operation(
        id='project.add_environment_source', title='Add Source', workspace='specify',
        summary='Name an object as a source of an event. Whether it is simulated or measured '
                'and its content hash are read from it. The weight and the uncertainty adder '
                'are for a combination that reads them.',
        params=(ENVIRONMENT, SOURCE, EVENT,
                Param('source_class', 'Class', 'enum',
                      options=tuple(Option(each, each.capitalize()) for each in CLASSES)),
                Param('weight', 'Weight', 'number', default=1.0, min=0.0, step=0.1),
                Param('uncertainty_db', 'Uncertainty adder', 'number', default=0.0, unit='dB',
                      min=0.0, step=0.5)),
        outputs=('table',), run=add_source, edits=True),
    Operation(
        id='project.remove_environment_source', title='Remove Source', workspace='specify',
        summary='Take a source out of an event. The object stays in the project.',
        params=(ENVIRONMENT, EVENT, Param('name', 'Source', 'string')),
        outputs=('table',), run=remove_source, edits=True),
    Operation(
        id='project.plan_specifications', title='What It Issues', workspace='specify',
        summary='What a service life will issue, an event at a time, and every revision it '
                'has issued.',
        params=(ENVIRONMENT,), outputs=('table',), run=plan),
    Operation(
        id='project.start_derivation', title='Start Derivation', workspace='specify',
        summary='Start the record of how a specification is derived for an event, or the '
                'next revision of one issued from it, keeping as many of its first steps as '
                'said.',
        params=(ENVIRONMENT, EVENT, Param('name', 'Name', 'string', default=''),
                Param('revises', 'Next revision of', 'enum', default='',
                      options_from='objects:derivation_record'),
                Param('steps_kept', 'Steps kept', 'integer', default=0, min=0, step=1)),
        outputs=('table',), run=start_derivation),
    Operation(
        id='project.add_derivation_step', title='Add Step', workspace='specify',
        summary='Record a step of a derivation that no operation recorded itself: its '
                'parameters and who chose each as JSON, and the objects it read and made, a '
                'name to a line.',
        params=(DERIVATION,
                Param('stage', 'Stage', 'enum', options=tuple(
                    Option(stage, STAGE_LABELS[stage]) for stage in STAGES)),
                Param('operation', 'Operation', 'string'),
                Param('params', 'Parameters (JSON)', 'string', default='{}'),
                Param('chosen', 'Who chose each (JSON)', 'string', default='{}'),
                Param('reads', 'Read', 'string', default=''),
                Param('produced', 'Made', 'string', default=''),
                Param('note', 'Note', 'string', default='')),
        outputs=('table',), run=append_step, edits=True),
    Operation(
        id='project.accept_derivation_finding', title='Accept a Finding', workspace='specify',
        summary='Record in a derivation that a named person accepts a finding or a condition, '
                'by its name and in their own words. The report prints it with their name.',
        params=(DERIVATION, Param('finding', 'Finding or condition', 'string'),
                Param('by', 'Accepted by', 'string'),
                Param('text', 'In your words', 'string', default='')),
        outputs=('table',), run=accept, edits=True),
    Operation(
        id='project.issue_derivation', title='Issue Revision', workspace='specify',
        summary='Freeze a derivation as the next revision and list its specification under '
                'the service life. The specification is what the last step made unless one '
                'is named. What an agent chose is approved by the person who issues it.',
        params=(DERIVATION, SPECIFICATION, Param('by', 'Issued by', 'string'),
                Param('approve_agent', 'Approve what an agent chose', 'boolean',
                      default=False)),
        outputs=('table',), run=issue, edits=True),
    Operation(
        id='project.replay_derivation', title='Replay Derivation', workspace='specify',
        summary='Run a derivation\'s operations again on copies of its sources and say, step '
                'by step, whether each gives what was recorded: to the bit, within the '
                'tolerance, or not.',
        params=(DERIVATION, Param('tolerance', 'Relative tolerance', 'number',
                                  default=TOLERANCE, min=0.0)),
        outputs=('reading', 'table'), run=replay_record),
)
