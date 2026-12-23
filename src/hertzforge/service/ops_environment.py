"""A service life and what is derived from it: the operations on an `Environment`'s events and
sources, on the record of a derivation (`core.derivation`), and on issuing it.

An operation that is a step of a derivation runs inside `step_of`, which writes the step to the
record named: the operation, its params, who chose each, and the hashes of what it read and made.
`run_operation` runs one by name, which is how a record is replayed."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, NamedTuple

from hertzforge.core.canonical import choice, plain
from hertzforge.core.derivation import STAGES, DerivationRecord, replay
from hertzforge.core.derivation import findings as waiting_on
from hertzforge.core.environment import (
    CHANGED,
    CLASSES,
    KINDS,
    MISSING,
    Environment,
    content_hash,
)
from hertzforge.core.fingerprint import DIFFERS, IDENTICAL, TOLERANCE, UNCONFIRMED, WITHIN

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
          'unconfirmed': 'Cannot confirm',
          'differs': 'Differs', 'not_compared': 'Nothing to compare', 'failed': 'Failed',
          'not_run': 'Not run', 'changed_in_place': 'Changed in place since'}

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
    both). `models` names the objects read whose values the result takes as a model's
    prediction: the step says they are of class model, and predicted."""

    def __init__(self) -> None:
        self.produced: list[str] = []
        self.note: str = ''
        self.references: list[str] = []
        self.quality: list[dict[str, Any]] = []
        self.presets: list[dict[str, Any]] = []
        self.models: list[str] = []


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
    for each in read:
        if each['name'] in step.models:
            each.update({'class': 'model', 'predicted': True})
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


def _who_chose(params: Mapping[str, Any], names: Iterable[str], given: bool = False
               ) -> dict[str, dict[str, Any]]:
    """Who chose each of these values of an event or a source: whoever asked, for one the request
    sent, or for every one where all of them were `given`."""
    names = tuple(names)
    sent = names if given or not isinstance(params, Resolved) else params.given
    return chosen_by(names, sent)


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
            params['duration_s'], params['occurrences'], params['location'],
            by=_who_chose(params, ('kind', 'duration_s', 'occurrences', 'location')))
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
    _edited(project, params['environment'], 'edit_event', params['event'], **change,
            by=_who_chose(params, (key for key in change if key != 'new_name'), given=True))
    return [_events(project, params['environment'])]


def remove_event(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.remove_environment_event`."""
    _edited(project, params['environment'], 'remove_event', params['event'])
    return [_events(project, params['environment'])]


def add_source(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_environment_source`: the label and the content hash are read from the object."""
    who = _who_chose(params, ('source_class', 'weight', 'uncertainty_db'))
    with core_refusals():
        project.add_source(params['environment'], params['event'], params['source'],
                           params['source_class'], params['weight'], params['uncertainty_db'],
                           {'class': who['source_class'], 'weight': who['weight'],
                            'uncertainty_db': who['uncertainty_db']})
    return [_events(project, params['environment'])]


def remove_source(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.remove_environment_source`: the object itself stays in the project."""
    _edited(project, params['environment'], 'remove_source', params['event'], params['name'])
    return [_events(project, params['environment'])]


def _revision_now(life: Environment, revision: Mapping[str, Any], project: Any) -> str:
    """Where an issued revision stands: superseded, changed since, or as issued."""
    later = life.superseded_by(revision)
    said = [] if later is None else [f'Superseded by revision {later}']
    return '; '.join([*said, *life.issued_state(revision, project)]) or 'As issued'


def plan(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.plan_specifications`: what the environment will issue, a row per event, and
    what it has issued, a row per revision, with whether the specification is still as issued."""
    name = params['environment']
    life = project[name]
    coming = [[each['event'], KINDS[each['kind']][0].upper() + KINDS[each['kind']][1:],
               f'{each["total_s"]:g}', str(each['sources']),
               ', '.join(f'{spec} revision {revision}' for spec, revision in each['issued']),
               each['status'], each['needs']] for each in life.plan(project)]
    issued = []
    for each in life.specifications:
        for revision in each['revisions']:
            issued.append([each['name'], each['event'], revision['revision'],
                           revision['specification'], revision['record'], revision['by'],
                           revision['at'],
                           _revision_now(life, revision, project)])
    return [v.table(f'{name} will issue', ('Event', 'Specified as', 'Total [s]', 'Sources',
                                           'Issued', 'Status', 'Needs'), coming),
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
    one issued from it. Who starts one from a record that is not as issued is kept: an agent is
    named as itself, whatever it sends."""
    agent = acting.agent()
    by = params['by'].strip() or None if agent is None else choice('agent', agent)
    with core_refusals():
        added = project.start_derivation(params['environment'], params['event'],
                                         params['name'].strip() or None,
                                         params['revises'] or None, params['steps_kept'], by)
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

    A person may say in `chosen` who chose each value; what it leaves out was chosen by whoever
    records the step. An agent has no say: every value it sends is its own choice, so that none
    passes for a default nobody looked at, or for a person's."""
    given = _json(params['params'], 'params')
    said = _json(params['chosen'], 'chosen')
    agent = acting.agent()
    if agent is not None:
        for name, by in said.items():
            if by not in ('agent', {'by': 'agent'}, choice('agent', agent)):
                raise refused(f'agent "{agent}" may not say who chose {name}: every value it '
                              'sends is recorded as its own choice', 'person_only')
        said = {}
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
    life = project.get(record.environment)
    waiting = [f'{param} in step {k + 1}' for k, param in record.unapproved()]
    if isinstance(life, Environment) and any(each['name'] == record.event
                                             for each in life.events):
        waiting += [f'{value} of {of}' for of, value in life.unapproved(record.event)]
    if waiting and not params['approve_agent']:
        raise refused('an agent chose ' + ', '.join(waiting)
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
    whether each gave what was recorded: to the bit, within the tolerance, not, or that the
    record holds too little to say. Nothing in the project changes."""
    name = params['derivation']
    record = project[name]
    with core_refusals():
        said = replay(project, record, tolerance=params['tolerance'])
    result = ('Every step gave what was recorded, to the bit' if said['identical'] else
              f'Every step gave what was recorded within {said["tolerance"]:.3g}, relative'
              if said['matches'] else 'It cannot be confirmed by an agent: it has a step only a '
              'person may take' if _unconfirmed_only(said) and any(
                  each['person_only'] for each in said['steps']) else
              'It cannot be confirmed: nothing was found to differ, and '
              'the record does not hold enough to say it is the same'
              if _unconfirmed_only(said) else 'It does not give what was recorded')
    rows = [v.row('Result', result, None, 'pass' if said['matches'] else 'warn')]
    if not record.intact:
        rows.append(v.row('Record', 'It was changed after it was issued', None, 'warn'))
    versions = sorted({step['software'] for step in record.steps} - {said['software']})
    if versions:
        rows.append(v.row('Version', f'Recorded with {", ".join(versions)} and run with '
                                     f'{said["software"]}', None, 'info'))
    inputs = [[each['name'] if each['now_called'] == each['name'] else
               f'{each["name"]}, now called {each["now_called"]}', _now(each), _largest([each]),
               each['recorded'], each['found'] or ''] for each in said['inputs']]
    apart = {(each['name'], each['recorded'] or '', each['found'] or ''): None
             for step in said['steps'] for each in step['linked']}
    beside = [] if not apart else [v.table(
        'Linked objects not as recorded', ('Object', 'Recorded SHA-256', 'SHA-256 now'),
        [list(each) for each in apart])]
    steps = [[str(each['step'] + 1), STAGE_LABELS[each['stage']], each['operation'],
              STATUS[each['status']], _largest(each['produced']), each['why'],
              ', '.join(made['name'] for made in each['produced']
                        if made['verdict'] == DIFFERS)]
             for each in said['steps']]
    return [v.reading(f'{name} run again', rows),
            v.table('Inputs', ('Object', 'Now', 'Largest relative difference',
                               'Recorded SHA-256', 'SHA-256 now'), inputs), *beside,
            v.table('Steps', ('Step', 'Stage', 'Operation', 'Result',
                              'Largest relative difference', 'Why', 'Not as recorded'), steps)]


def _unconfirmed_only(said: Mapping[str, Any]) -> bool:
    """Whether a replay that does not match found nothing that differs or failed."""
    found = {*(each['verdict'] for each in said['inputs']),
             *(each['status'] for each in said['steps'])}
    return UNCONFIRMED in found and found <= {IDENTICAL, WITHIN, UNCONFIRMED, 'not_compared'}


def _now(each: Mapping[str, Any]) -> str:
    """An input of a replay as its table says it, with what the comparison read."""
    if each['found'] is None:
        return 'Gone'
    if each['verdict'] == IDENTICAL:
        return 'As recorded'
    if each['verdict'] == DIFFERS:
        return 'Changed' + (f': {each["where"][0]}' if 'in place' in ''.join(each['where'])
                            else '')
    if each['verdict'] == UNCONFIRMED:
        return f'Cannot confirm: {"; ".join(each["where"])}'
    return (f'Same within {each["tolerance"]:.3g}, by '
            + ('every value' if each['by'] == 'values' else 'the sums over all its values'))


def _largest(compared: Sequence[Mapping[str, Any]]) -> str:
    """The largest relative difference of these comparisons; blank when one of them has no
    number to state."""
    found = [each['difference'] for each in compared]
    return f'{max(found):.3g}' if found and None not in found else ''


# ---- the stages -----------------------------------------------------------------------------


class Offered(NamedTuple):
    """An operation offered at a stage: its id, and the kinds of event it is for (every kind
    when None)."""

    op: str
    kinds: tuple[str, ...] | None = None


#: kinds specified by a spectrum: a density, tones over one, or a shock response spectrum
_SPECTRA = ('random', 'random_and_tones', 'shock')
#: kinds with an autospectral density in what is specified
_DENSITY = ('random', 'random_and_tones')
_BY_HAND = Offered('project.add_derivation_step')

#: What is offered at each stage of a derivation, in the order it is listed: the one table the
#: Specify workspace is filled from. To offer an operation, add its `Offered` to the stage it
#: records its step at, naming the kinds of event it is for when it is not for all of them; the
#: shell reads the ids and draws each form from the operation's own descriptor, so nothing
#: changes there. The operation needs `workspace='specify'`, the `INSIDE` param and a body run
#: in `step_of` with the same stage; one that makes no step (a reading, or an edit in place) is
#: offered without them, and is then not in the record. An operation is at one stage, except
#: Add Step, which records work at any.
STAGE_OPERATIONS: dict[str, tuple[Offered, ...]] = {
    'sources': (Offered('project.start_derivation'), Offered('project.add_environment_event'),
                Offered('project.edit_environment_event'),
                Offered('project.remove_environment_event'),
                Offered('project.add_environment_source'),
                Offered('project.remove_environment_source'),
                Offered('project.new_environment'),
                Offered('project.create_specification', _DENSITY)),
    'screen': (_BY_HAND,),
    'reduce': (_BY_HAND,),
    'combine': (Offered('project.derive_specification', _SPECTRA),
                Offered('project.field_limit', _SPECTRA),
                # combining, shaping and margins for a random event
                Offered('project.combine_sources', _DENSITY),
                _BY_HAND),
    'shape': (Offered('project.edit_specification', _DENSITY),
              Offered('project.set_breakpoint', _DENSITY),
              Offered('project.add_breakpoint', _DENSITY),
              Offered('project.remove_breakpoint', _DENSITY),
              Offered('project.set_band_edge', _DENSITY),
              Offered('project.specification_areas', _DENSITY),
              # combining, shaping and margins for a random event
              Offered('project.shape_profile', _DENSITY),
              _BY_HAND),
    'margin_duration': (Offered('project.fatigue', (*_DENSITY, 'replication')),
                        Offered('project.scale_specification', _DENSITY),
                        # combining, shaping and margins for a random event
                        Offered('project.add_margin', _DENSITY),
                        _BY_HAND),
    'check_issue': (Offered('project.plan_specifications'),
                    Offered('project.replay_derivation'),
                    Offered('project.drive_prediction', _DENSITY),
                    Offered('project.notch_prediction', _DENSITY),
                    # tailoring to an article model, and the test series (`ops_specify_tailor`)
                    Offered('project.import_article_model', _DENSITY),
                    Offered('project.set_model_ledger', _DENSITY),
                    Offered('project.new_tailoring_policy', _DENSITY),
                    Offered('project.tailor_specification', _DENSITY),
                    Offered('project.attach_article_model', _DENSITY),
                    Offered('project.tailor_notches', _DENSITY),
                    Offered('project.tailor_feasibility', _DENSITY),
                    Offered('project.tailor_response', _DENSITY),
                    Offered('project.new_test_series'), Offered('project.add_series_test'),
                    Offered('project.edit_series_test'), Offered('project.remove_series_test'),
                    Offered('project.test_series'),
                    Offered('project.accept_derivation_finding'),
                    Offered('project.issue_derivation'), _BY_HAND,
                    # check and issue (service.ops_specify_issue)
                    Offered('project.open_findings'), Offered('project.check_feasibility'),
                    Offered('project.issue_to_random', ('random',)),
                    Offered('project.issue_to_mimo_random', ('random',)),
                    Offered('project.issue_to_mixed', _DENSITY),
                    Offered('project.issue_to_sine'),
                    Offered('project.issue_to_srs', ('shock',)),
                    Offered('project.issue_to_classical_shock', ('shock', 'replication')),
                    Offered('project.issue_to_twr', ('shock', 'replication'))),
}
# ops_specify_tones: tones on a random floor, and replication, before Add Step
for _stage, _offered in {
        'reduce': (Offered('project.find_tones', _DENSITY),),
        'combine': (Offered('project.lift_tones', _DENSITY),),
        'shape': (Offered('project.mixed_specification', ('random_and_tones',)),),
        'margin_duration': (Offered('project.margin_on_tones', ('random_and_tones',)),),
        'check_issue': (Offered('project.replication_reference', ('replication',)),)}.items():
    STAGE_OPERATIONS[_stage] = (*STAGE_OPERATIONS[_stage][:-1], *_offered,
                                STAGE_OPERATIONS[_stage][-1])

# the Screen and Reduce stages (`ops_specify_screen`)
STAGE_OPERATIONS['screen'] = (Offered('project.screen_data'),
                              Offered('project.apply_finding_action'),
                              Offered('project.screen_findings'), *STAGE_OPERATIONS['screen'])
STAGE_OPERATIONS['reduce'] = (Offered('project.suggest_reduction'),
                              Offered('project.reduce_data'), *STAGE_OPERATIONS['reduce'])
# mission and damage: ahead of Add Step, which stays last
for _stage, _offers in (
        ('combine', (Offered('project.life_damage', _DENSITY),)),
        ('margin_duration', (Offered('project.suggest_test_track', _DENSITY),
                             Offered('project.damage_test', _DENSITY),
                             Offered('project.compress_test', _DENSITY),
                             Offered('project.damage_test_margin', _DENSITY)))):
    STAGE_OPERATIONS[_stage] = (*STAGE_OPERATIONS[_stage][:-1], *_offers, _BY_HAND)

# shock events (`ops_specify_shock`)
for _stage, _ops in {
        'screen': ('project.suggest_shock_settings', 'project.screen_shocks',
                   'project.condition_shocks'),
        'reduce': ('project.reduce_shocks',), 'combine': ('project.limit_shocks',),
        'shape': ('project.shape_shock',), 'margin_duration': ('project.margin_shock',),
        'check_issue': ('project.synthesize_shock_pulse', 'project.replicate_shock')}.items():
    STAGE_OPERATIONS[_stage] = (*(Offered(op, ('shock',)) for op in _ops),
                                *STAGE_OPERATIONS[_stage])

# several shakers (ops_specify_mimo): a matrix is of the sources, not of the kind of event
STAGE_OPERATIONS['combine'] += (Offered('project.derive_reference_matrix', _DENSITY),
                                Offered('project.derive_limit_rebuild', _DENSITY),
                                Offered('project.reference_from_levels', _DENSITY))
STAGE_OPERATIONS['shape'] += (Offered('project.derive_table_reference', _DENSITY),)
STAGE_OPERATIONS['check_issue'] += (Offered('project.expand_field', _DENSITY),
                                    Offered('project.choose_gauges_and_controls', _DENSITY),
                                    Offered('project.preview_lab_test', _DENSITY),
                                    Offered('project.write_reference_folder', _DENSITY))

# Add Step stays last wherever it is offered
for _stage, _offers in STAGE_OPERATIONS.items():
    if _BY_HAND in _offers:
        STAGE_OPERATIONS[_stage] = (*(each for each in _offers if each != _BY_HAND), _BY_HAND)

NOT_STARTED, IN_WORK, DONE, NEEDS_A_PERSON = 'Not started', 'In work', 'Done', 'Needs a person'


def offered_at(stage: str, kind: str) -> list[str]:
    """The ids of the operations offered at a stage for a kind of event."""
    return [op for op, kinds in STAGE_OPERATIONS[stage] if kinds is None or kind in kinds]


def _said_of_steps(steps: Sequence[Mapping[str, Any]]) -> str:
    """The steps of one stage in a line: what each ran, and what they made."""
    said = '; '.join(dict.fromkeys(_op_title(step['operation']) for step in steps))
    made = dict.fromkeys(entry['name'] for step in steps for entry in step['produced'])
    return said + (f' made {", ".join(made)}' if made else '')


def _op_title(op_id: str) -> str:
    """An operation's title; its name as recorded for one nothing serves."""
    try:
        return _operation(op_id).title
    except KeyError:
        return op_id


def _choices(record: DerivationRecord) -> list[list[str]]:
    """Every value of a record's steps and who chose it, a row each. The word is in capitals as
    the workspace shows it: an agent's choice a person approved is `APPROVED`."""
    rows = []
    for k, step in enumerate(record.steps):
        try:
            labels = {param.name: param.label for param in _operation(step['operation']).params}
        except KeyError:
            labels = {}
        for name, chosen in step['chosen'].items():
            approved = chosen.get('approved_by')
            value = step['params'][name]
            rows.append([str(k + 1), labels.get(name, name),
                         value if isinstance(value, str) else json.dumps(value),
                         'APPROVED' if approved else chosen['by'].upper(),
                         approved or chosen.get('name') or ''])
    return rows


def stages(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.derivation_stages`: where a derivation stands, a row per stage, what waits for
    a person, what each step did, and who chose each value. Of a derivation, or of an event
    before one is started. Nothing is changed."""
    name = params['derivation']
    record: DerivationRecord | None = None
    if name:
        if params['environment'] or params['event']:
            raise bad_request('a derivation says which event it is of: give it alone, or an '
                              'environment and an event')
        record = project[name]
        of, wanted = record.aliases.get(record.environment, record.environment), record.event
    elif params['environment'] and params['event']:
        of, wanted = params['environment'], params['event']
    else:
        raise bad_request('stages are read of a derivation, or of an environment and its event')
    life = project.get(of)
    if not isinstance(life, Environment):
        life = None
    event = None if life is None else next(
        (each for each in life.events if each['name'] == wanted), None)
    if event is None and record is None:
        raise refused(f'{of} has no event {wanted!r}')
    if record is not None and record.frozen and record.event_held is not None:
        # an issued record is of the event as it was then
        event = record.event_held
    kind = 'random' if event is None else event['kind']

    findings = waiting_on(project, record, life, event)
    waiting = {stage: sum(1 for each in findings if each[0] == stage) for stage in STAGES}
    steps = [] if record is None else record.steps
    at = {stage: [step for step in steps if step['stage'] == stage] for stage in STAGES}
    sources = [] if event is None else event['sources']
    issued = record is not None and record.frozen
    rows = []
    for k, stage in enumerate(STAGES):
        begun = bool(at[stage]) or (stage == 'sources' and bool(sources))
        later = any(at[each] for each in STAGES[k + 1:])
        state = (NEEDS_A_PERSON if waiting[stage] else
                 DONE if issued and (begun or stage == 'check_issue') else
                 NOT_STARTED if not begun else DONE if later else IN_WORK)
        said = [_said_of_steps(at[stage])] if at[stage] else []
        if stage == 'sources' and sources:
            said.insert(0, f'{len(sources)} source{"s" * (len(sources) != 1)}: '
                        + ', '.join(each['object'] for each in sources))
        if stage == 'check_issue' and issued:
            said.append(f'Issued as revision {record.revision} by {record.issued["by"]}')
        rows.append([STAGE_LABELS[stage], state, '; '.join(said),
                     ', '.join(offered_at(stage, kind)), str(waiting[stage] or '')])
    views = [v.table('Stages', ('Stage', 'State', 'Summary', 'Operations', 'Waiting'), rows),
             v.table('Waiting for a person', ('Stage', 'Finding', 'Default action', 'Can be accepted'),
                     [[STAGE_LABELS[stage], said, action, 'Yes' if accepts else 'No']
                      for stage, said, action, accepts in findings])]
    if record is not None:
        views += [v.table(f'{name}, {record.describe()}',
                          ('Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'),
                          [[str(k + 1), STAGE_LABELS[step['stage']],
                            _op_title(step['operation']), step['operation'],
                            ', '.join(entry['name'] for entry in step['reads']),
                            ', '.join(entry['name'] for entry in step['produced']),
                            step['note']] for k, step in enumerate(steps)]),
                  v.table('Who chose each value',
                          ('Step', 'Parameter', 'Value', 'Chosen by', 'Name'),
                          _choices(record))]
    return views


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
                'said. One that was changed after it was issued is revised only by a person who '
                'is named, and the new record says so.',
        params=(ENVIRONMENT, EVENT, Param('name', 'Name', 'string', default=''),
                Param('revises', 'Next revision of', 'enum', default='',
                      options_from='objects:derivation_record'),
                Param('steps_kept', 'Steps kept', 'integer', default=0, min=0, step=1),
                Param('by', 'Started by', 'string', default='')),
        outputs=('table',), run=start_derivation),
    Operation(
        id='project.derivation_stages', title='Stages', workspace='specify',
        summary='Where a derivation stands: each of its seven stages with its state, what was '
                'done at it, the operations offered there for this kind of event and what '
                'waits for a person; then every step, and who chose each value.',
        params=(Param('derivation', 'Derivation', 'enum', default='',
                      options_from='objects:derivation_record'), Param('environment', 'Environment, with no derivation yet', 'enum',
                                   options_from='objects:environment', default=''),
                Param('event', 'Event, with no derivation yet', 'string', default='')),
        outputs=('table',), run=stages),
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
                'tolerance, not, or that the record holds too little to say.',
        params=(DERIVATION, Param('tolerance', 'Relative tolerance', 'number',
                                  default=TOLERANCE, min=0.0)),
        outputs=('reading', 'table'), run=replay_record),
)
