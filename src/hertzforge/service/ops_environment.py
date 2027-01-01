"""A service life and what is derived from it: the operations on an `Environment`'s events and
sources, on the record of a derivation (`core.derivation`), and on issuing it.

An operation that is a step of a derivation runs inside `step_of`, which writes the step to the
record named: the operation, its params, who chose each, and the hashes of what it read and made.
`run_operation` runs one by name, which is how a record is replayed."""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from difflib import get_close_matches
from functools import partial
from typing import Any, NamedTuple

from hertzforge.core import names_said
from hertzforge.core.acts import PERSON, STATION
from hertzforge.core.brought_in import ON_ITS_WORD, confirm, says, waits, with_it
from hertzforge.core.canonical import choice, plain
from hertzforge.core.canonical import text as file_text
from hertzforge.core.derivation import (
    BY_HAND,
    IN_PLACE,
    SOURCES_CHANGED,
    STAGES,
    UNDONE,
    WHOLE_STEP,
    DerivationRecord,
    OpenFinding,
    being_replayed,
    ends_of_chain,
    event_of,
    is_raised,
    made_from,
    named_content,
    open_findings,
    origin_since,
    raised_as,
    replay,
    since_issue,
    since_said,
    sources_unread,
    void_acceptances,
    what_stands,
)
from hertzforge.core.derivation_inputs import agent_waiting
from hertzforge.core.environment import (
    CHANGED,
    CLASSES,
    KIND_LABELS,
    KINDS,
    MISSING,
    ORIGINS,
    Environment,
    by_a_map,
    content_hash,
    how_mapped,
    mapped_is,
    nothing_changes,
)
from hertzforge.core.event_lineage import current_matrices
from hertzforge.core.fingerprint import DIFFERS, IDENTICAL, TOLERANCE, UNCONFIRMED, WITHIN
from hertzforge.core.person_name import named
from hertzforge.core.specify_findings import SpecifyFinding, field_cleared, first_few
from hertzforge.core.wording import Needs, at_revision, count_of, joined, unmarked, when_said

from . import acting, display_units, kept_values, op_progress, replay_words, typed_units
from . import views as v
from .by_rules import _BY_RULES, _FOUND
from .descriptors import REQUIRED, Operation, Option, Param, Resolved
from .mapped_waveforms import of_a_mapped
from .parsing import parse_id_runs
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .redo import MadeAgain, asks_first, step_done_again
from .stale_together import KIND, members, together
from .step_facts import CALLED, facts_of
from .whole_steps import all_whole

#: the kinds of object that hold a person's acts, which an import may bring
BROUGHT = ('test_series', 'tailoring_policy', 'environment', 'derivation_record', 'article_model',
           'component', 'component_map', 'report')

ENVIRONMENT = Param('environment', 'Environment', 'enum', options_from='objects:environment')
DERIVATION = Param('derivation', 'Derivation', 'enum', options_from='objects:derivation_record')
#: the derivation an operation is a step of, or '' for one run on its own
INSIDE = Param('derivation', 'Step of', 'enum', options_from='objects:derivation_record',
               default='')
#: the operations of other workspaces that are a step when a derivation is named, and that an
#: agent may run on their own as well: they are the analysis everyone runs, and a derivation is
#: one place they are used. Every other operation that takes a derivation is this workspace's,
#: and an agent has to name it, so that what it chose is recorded
ALONE = frozenset(f'project.{name}' for name in (
    'derive_specification', 'field_limit', 'octave_bands', 'fatigue', 'create_specification',
    'edit_specification', 'set_breakpoint', 'add_breakpoint', 'remove_breakpoint',
    'scale_specification', 'set_band_edge', 'check_feasibility'))
EVENT = Param('event', 'Event', 'string')
#: the number that leaves an event's duration or count as it is
UNCHANGED = -1
DURATION = Param('duration_s', 'Duration, each time (more than 0)', 'number', unit='s', min=0.0)
#: what a derivation can start from
SOURCE = Param('source', 'Source', 'enum',
               options_from='objects:psd|srs|time_history|sine_level|sine_level_set|specification|'
                            'shock_specification|transient_specification|'
                            'sine_sweep_specification')
#: the objects after the first that Add Source makes sources in the same step
MORE_SOURCES = Param('more', 'And these, one name a line', 'string', default='', multiline=True)
SPECIFICATION = Param('specification', 'Specification', 'enum', default='',
                      options_from='objects:specification|shock_specification|'
                                   'transient_specification|sine_sweep_specification')

STAGE_LABELS = {'sources': 'Sources', 'screen': 'Screen', 'reduce': 'Reduce',
                'combine': 'Combine', 'shape': 'Shape', 'margin_duration': 'Margin and duration',
                'check_issue': 'Check and issue'}
#: what a person states of an object that does not say where its values came from
ORIGIN = Param('origin', 'Origin, where the source does not say', 'enum', default='',
               options=(Option('', 'Not stated'),
                        *(Option(each, each.capitalize()) for each in ORIGINS)))
KIND_OPTIONS = tuple(Option(kind, KIND_LABELS[kind]) for kind in KINDS)

#: what a replay says of a step, as a table shows it
STATUS = {'identical': 'Identical', 'within_tolerance': 'Same within tolerance',
          'unconfirmed': 'Cannot confirm',
          'differs': 'Differs', 'not_compared': 'Nothing to compare', 'failed': 'Failed',
          'not_run': 'Not run', 'changed_in_place': 'Changed in place since',
          'sources_changed': 'Sources changed since issue',
          'by_hand': 'Recorded by hand: not replayed'}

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


def _records_itself(op_id: str) -> bool:
    """Whether an operation takes the derivation it is a step of, or is this workspace's, where
    one that takes none makes no step."""
    try:
        op = _operation(op_id)
    except KeyError:
        return False
    return op.workspace == 'specify' or INSIDE in op.params


def chosen_by(params: Iterable[str], given: Collection[str]) -> dict[str, dict[str, Any]]:
    """Who chose each of these params, by name: whoever asked for the operation, a person or the
    agent by name, for one the request sent (`given`), its default's own value included, and
    `default` for one it left out or said its form had filled in (`acting.preselected`). A form
    that sends every field and says neither says a person chose every one."""
    agent, given = acting.agent(), set(given) - acting.preselected()
    who = acting.person() if agent is None else choice('agent', agent)
    return {name: who if name in given else choice('default') for name in params}


def who_chose(params: Resolved, name: str) -> str:
    """Who chose a param of the operation running: 'person', 'agent' or 'default', as its step
    says or will say. In a replay it is as the step was recorded."""
    return choice_of(params, name)['by']


def choice_of(params: Resolved, name: str) -> dict[str, Any]:
    """The same, with the name of who chose it where there is one (`core.canonical.choice`)."""
    replayed = being_replayed()
    if replayed is not None:
        held = replayed.record.steps[replayed.step]['chosen']
    else:
        held = {**chosen_by([name], params.given), **_BY_RULES.get()[1]}
    return held.get(name, choice('default'))


class Step:
    """A step being made: the operation adds the names of what it `produced`, a `note`, the
    `references` it rests on, the `quality` of the records it read, each entry naming its
    `record`, and the named `presets` it used (`DerivationRecord.append_step` gives the keys of
    both). `of` says which of the objects read each product was made of, where that is not all of
    them: the event's word on a source follows it by that. `models` names the objects read whose
    values the result takes as a model's prediction: the step says they are of class model, and
    predicted. `labels` holds, by the param that names an object read, the label of an origin
    stated for it (`core.environment.stated_label`). `chosen` says who chose a param where it was
    not whoever asked: one kept from an earlier step."""

    def __init__(self) -> None:
        self.produced: list[str] = []
        self.note: str = ''
        self.references: list[str] = []
        self.quality: list[dict[str, Any]] = []
        self.presets: list[dict[str, Any]] = []
        self.models: list[str] = []
        self.labels: dict[str, str | None] = {}
        self.of: dict[str, list[str]] = {}
        self.chosen: dict[str, Any] = {}
        #: an agent's choice inside a policy a person signed, which every value it chose is
        self.within: Mapping[str, Any] | None = None
        #: the step, from 0, that this one takes the place of (`redo.step_done_again`)
        self.again: int | None = None


@contextmanager
def step_of(project: Any, op_id: str, params: Mapping[str, Any], stage: str,
            reads: Mapping[str, Sequence[str]]) -> Iterator[Step]:
    """Run the body of an operation as a step of the derivation its `derivation` param names,
    and record it when it succeeds; with none named, just run it.

    `params` are the operation's params as `Operation.resolve` gave them, which say what the
    request sent (`Resolved.given`), and `reads` the objects it reads, by the param
    that names them. They are hashed before the body runs, and an issued derivation is refused
    before it, so a refused step leaves nothing behind."""
    from . import levels_lowered
    from .ops_specify_tailor import keeps_notches  # it reads this module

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
    offered = _opened_with(project, name, op_id, params)
    read = [{'name': each, 'sha256': content_hash(project[each]), 'param': param,
             'label': getattr(project[each], 'source', None)}
            for param, names in reads.items() for each in names]
    # the record is not a param of the step: a replay runs the operation outside one
    held = {key: value for key, value in params.items() if key != 'derivation'}
    can_be_held(held)
    typed_units.recorded(op_id, held)
    again = step.again = step_done_again(project, record, op_id, stage, held, read)
    if again is not None and asks_first():
        of = list(dict.fromkeys(each['name'] for each in read))
        title = _op_title(op_id)
        raise refused(f'Step {again + 1}, {title}, was done before on {first_few(of, "objects")}. '
                      f'Run it again and replace step {again + 1}? What was made from it is out of '
                      'date until it is done again too, and one Undo puts it back.',
                      'replaces_step', {'step': again + 1, 'operation': op_id, 'title': title,
                                        'reads': of})
    aside = None if again is None else MadeAgain(project, name, again, read, held)
    kept_notches = keeps_notches(project, op_id, [each['name'] for each in read])
    moved = levels_lowered.watched(project, name, op_id, stage, [each['name'] for each in read])
    with nullcontext() if aside is None else aside.running():
        yield step
    kept_notches(step.produced)
    levels_lowered.put(step.quality, moved(step.produced))
    for each in read:
        if each['name'] in step.models:
            each.update({'class': 'model', 'predicted': True})
        if each['param'] in step.labels:
            each['label'] = step.labels[each['param']]
    step.quality += [{'record': of, 'notes': [found.describe()], 'findings': [found.as_dict()]}
                     for of, found in _FOUND.get() if of in {each['name'] for each in read}]
    told = {found.get('record_name') for each in step.quality for found in each.get('findings', ())
            if found['kind'] == 'rests_on_mapping'}
    for of in dict.fromkeys(each['name'] for each in read):
        if of in project and project.rests_on_mapping(of):
            if of in told:
                continue                        # the step says it itself, with the mapping's check
            entry = next((each for each in step.quality if each.get('record') == of), None)
            if entry is None:
                step.quality.append(entry := {'record': of})
            entry.setdefault('findings', []).append(SpecifyFinding.of(
                'rests_on_mapping', record_name=of,
                effect=f'It was {(how := _how_behind(project, name, of))}, so it and what is made from '
                       f'it are {mapped_is(how)}, and ' + (
                           f'no better than the check of that mapping: {check}.'
                           if (check := _check_behind(project, name, of)) else
                           'no check of that mapping against a measurement is held with it.')).as_dict())
    for of, found in of_a_mapped(project, params, [each['name'] for each in read], step.produced):
        step.quality.append({'record': of, 'findings': [found.as_dict()]})
    # said only where there is one, so a step without reads as it did in the journal
    said = {key: plain(value) for key, value in (('quality', step.quality),
                                                 ('presets', step.presets)) if value}
    if acting.agent() is not None and step.within is None:
        # an agent's step is the agent's though every value of it is a default
        said['recorded_by'] = choice('agent', acting.agent())
    why, kept = _BY_RULES.get()
    chosen = chosen_by(held, params.given - offered)
    if step.within is not None:
        chosen = {key: step.within if who['by'] == 'agent' else who for key, who in chosen.items()}
    with core_refusals():
        project.append_step(name, stage, op_id, held,
                            {**chosen, **kept, **step.chosen}, read,
                            _made_of(project, step), joined((step.note, why, typed_units.noted(held))),
                            step.references, **said)
        if name in project._before_brought:         # that was not the last thing done any more
            project._before_brought = {held: each for held, each in
                                       project._before_brought.items() if held != name}
        if again is not None and aside is not None:
            _edited(project, name, 'replace_step', again, chosen_by(['it'], ['it'])['it'])
            aside.settle()


def can_be_held(params: Mapping[str, Any]) -> None:
    """Refuse, before a step makes anything, params that no record or no file can hold."""
    with core_refusals():
        plain(params)
        for value in params.values():
            if isinstance(value, str):
                file_text(value)


def _opened_with(project: Any, name: str, op_id: str, params: Resolved) -> frozenset[str]:
    """`source` and `more` where they name what a form opens with ticked, the event's measured
    sources as the last step left each: nobody chose those, though a form sends them. What an
    agent names is its own choice all the same."""
    from .ops_specify_flow import _measured  # it reads this module

    source = _params_of(op_id).get('source')
    if acting.agent() is not None or source is None or not source.kinds \
            or 'more' not in params or 'source' not in params.given:
        return frozenset()
    named = [params['source'], *filter(None, map(str.strip, params['more'].split('\n')))]
    if sorted(named) != sorted(_measured(project, name, source.kinds, op_id)):
        return frozenset()
    return frozenset(('source', 'more'))


def _behind(project: Any, derivation: str, name: str) -> list[str]:
    """An object and what the steps of a derivation made it from, of those the project has."""
    behind = [name]
    for step in reversed(project[derivation].steps):
        for k, made in enumerate(step['produced']):
            if made['name'] in behind:
                behind += [each for each in made_from(step, k) if each not in behind]
    return [each for each in behind if each in project]


def _how_behind(project: Any, derivation: str, name: str) -> str:
    """How an object that rests on a mapping was mapped, or what the steps made it from: a limit's
    own comment says its statistic."""
    return how_mapped(project[name]) or how_mapped(*(
        project[each] for each in _behind(project, derivation, name))) or 'expanded through mode shapes'


def _check_behind(project: Any, derivation: str, name: str) -> str:
    """How the check of the mapping came out that an object, or what the steps made it from, rests on,
    each result once however many records have it; '' where none was made."""
    from hertzforge.core.component_map import NOT_CHECKED

    from .ops_specify_mimo import _check_of  # it reads this module

    said = _check_of(project[name]) or '; '.join(
        each for one in _behind(project, derivation, name) if (each := _check_of(project[one])))
    out: dict[str, None] = {}
    for each in filter(None, said.split('; ')):
        head, _colon, rest = each.partition(': ')
        words = rest if head in project else each            # a mark names the record its check is of
        if words != NOT_CHECKED:
            out[words] = None
    return '; '.join(out)


def _made_of(project: Any, step: Step) -> list[Any]:
    """What a step produced, as `Project.append_step` takes it: by name, with what it was made
    of where the operation said."""
    return [name if name not in step.of else
            {'name': name, 'sha256': content_hash(project[name]), 'of': step.of[name],
             'label': getattr(project[name], 'source', None)} for name in step.produced]


def run_operation(project: Any, op_id: str, params: Mapping[str, Any]) -> list[dict]:
    """Run an operation by its id on `project`, its missing params their defaults: how a
    replay runs a step. KeyError for an id nothing serves.

    An operation that writes a file, or is a person's alone, is refused, as are this module's
    own: a record says what was computed, and replaying one computes and does nothing else. For
    an agent its params may name only the files an agent's request may."""
    from . import agent_levels, agent_paths, projects

    op = _named_operation(op_id)
    if op is None:
        raise KeyError(op_id)
    level = agent_levels.OPERATIONS.get(op.id)
    if level is None or level > agent_levels.PLAN or op in OPERATIONS:
        raise refused(f'{op.title} is not run by a replay, which only computes')
    if acting.agent() is not None:
        agent_paths.check('op.run', {'op': op.id, 'params': params})
    values = op.resolve(params, objects={name: projects.kind_of(obj)
                                         for name, obj in project.items()},
                        verbs=projects.verbs_for(op, project))
    # what a form filled in is said of its own operation's params, not of the ones run in it
    return acting.with_preselected((), op.run, project, values)


def _named_operation(op_id: str) -> Operation | None:
    """The operation a step names, by its id or, as a step recorded by hand may, by the title one
    alone has; None where it names none."""
    from .server import OPERATIONS as served

    titled = [op for op in served if op.title == op_id]
    return next((op for op in served if op.id == op_id),
                titled[0] if len(titled) == 1 else None)


def cannot_run(project: Any, op_id: str, params: Mapping[str, Any]) -> str:
    """Why what a step recorded by hand says cannot be run again, in words; '' where it names an
    operation that only computes, and everything that operation has to be told."""
    from . import agent_levels, projects

    op = _named_operation(op_id)
    if op is None:
        return f'the package has no operation called "{op_id}"'
    level = agent_levels.OPERATIONS.get(op.id)
    if level is None or level > agent_levels.PLAN or op in OPERATIONS:
        return f'{op.title} is not run by a replay, which only computes'
    unsaid = [param.label for param in op.params
              if param.default is REQUIRED and param.name not in params]
    if unsaid:
        return f'the step does not say what {op.title} is to be given: {", ".join(unsaid)}'
    try:
        op.resolve(params, objects={name: projects.kind_of(obj)
                                    for name, obj in project.items()},
                   verbs=projects.verbs_for(op, project))
    except ProtocolError as error:
        return f'{op.title} does not take what the step says: {error}'
    return ''


# ---- the environment ------------------------------------------------------------------------


def _edited(project: Any, name: str, method: str, *args: Any, **kwargs: Any) -> Any:
    """Call an environment's or a record's own method, in the journal as a script would call
    it."""
    with core_refusals():
        project.check_not_issued(name)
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


def unit_words(unit: str) -> str:
    """The article a source was measured on, 'unit' said once: 'unit A' for A and for Unit A."""
    said = re.sub(r'^unit\s+', '', unit.strip(), flags=re.IGNORECASE)
    return f'unit {said or unit}'


def _tag(project: Any, source: Mapping[str, Any]) -> str:
    """A source's class, or `mapped` for one a map to a component gave."""
    held = project.get(source['object'])
    how = (source.get('mapped') or {}).get('reached') or ('' if held is None else how_mapped(held))
    return 'mapped' if by_a_map(how) else source['class']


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
                     ', '.join(f'{s["object"]} ({_tag(project, s)}, {label_words(s["label"])}'
                               + (f', {unit_words(s["unit"])}' if s.get('unit') else '') + ')'
                               for s in event['sources']),
                     '; '.join(moved)])
    return v.table(f'Events of {name}',
                   ('Event', 'Kind', 'Duration [s]', 'Occurrences', 'Total [s]', 'Location',
                    'Sources', 'Since added'), rows)


def create_environment(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.new_environment`: an empty service life."""
    if not params['name'].strip():
        raise bad_request('an environment needs a name', of_param('name'))
    with core_refusals():
        added = project.new_environment(params['name'].strip(), params['title'], params['notes'])
    return [_events(project, added)]


def add_event(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_environment_event`."""
    _edited(project, params['environment'], 'add_event', params['event'], params['kind'],
            params['duration_s'], params['occurrences'], params['location'],
            by=_who_chose(params, ('kind', 'duration_s', 'occurrences', 'location')))
    return [_events(project, params['environment'])]


def _a_persons_to_change(project: Any, environment: str, event: str) -> None:
    """Refuse an agent that changes an event an issued revision rests on, or its sources: the
    event it was issued from, or another of the life one of its steps used."""
    agent, life = acting.agent(), project[environment]
    if agent is None:
        return
    for name, record in project.items():
        if not isinstance(record, DerivationRecord) or not record.frozen or \
                record.aliases.get(record.environment, record.environment) != environment:
            continue
        used = {entry['event'].get('name') for step in record.steps
                for entry in step.get('quality', ()) if isinstance(entry.get('event'), Mapping)}
        if event in {event_of(record, life), *map(record.event_now, used - {record.event})}:
            raise refused(f'{at_revision(record.specification["name"], record.revision)}, issued from '
                          f'{name}, rests on the event {event}, so changing it or its sources is a '
                          f'person\'s act; agent "{agent}" may not. Tell the person: what you would '
                          'change and why, and that they edit the event', 'person_only')


def edit_event(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.edit_environment_event`: what is left at its default stays as it is. A form sends
    every field, so the number that changes nothing is one no event can have."""
    change: dict[str, Any] = {}
    if params['new_name'].strip():
        change['new_name'] = params['new_name'].strip()
    if params['kind']:
        change['kind'] = params['kind']
    for key, what, least in (('duration_s', 'lasts', 'more than 0 s'),
                             ('occurrences', 'happens', 'once or more')):
        if params[key] == UNCHANGED:
            continue
        if params[key] <= 0:
            raise bad_request(f'an event {what} {least}, not {params[key]:g}: type how '
                              f'{"long" if key == "duration_s" else "often"}, or {UNCHANGED} to '
                              'leave it as it is', of_param(key))
        change[key] = params[key]
    if params['clear_location']:
        if params['location'].strip():
            raise bad_request(f'the location {params["location"].strip()!r} was typed and No '
                              'location was ticked: do one of the two')
        change['location'] = ''
    elif params['location'].strip():
        change['location'] = params['location']
    if not change:
        raise refused('nothing was given to change', detail=of_param(*(
            param for param in params if param not in ('environment', 'event'))))
    _a_persons_to_change(project, params['environment'], params['event'])
    with core_refusals():
        project.edit_event(
            params['environment'], params['event'], **change,
            by=_who_chose(params, (key for key in change if key != 'new_name'), given=True))
    return [_events(project, params['environment'])]


def _said_who_removed(project: Any, what: str) -> None:
    """A line of the journal naming the agent that took something out of a service life, which
    keeps nothing of what is not there any more."""
    agent = acting.agent()
    if agent is not None:
        with project.journal_as(f'# the line above was asked for by agent {agent!r}, which took '
                                f'{what} out'):
            pass


def remove_event(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.remove_environment_event`."""
    _a_persons_to_change(project, params['environment'], params['event'])
    _edited(project, params['environment'], 'remove_event', params['event'])
    _said_who_removed(project, f'the event {params["event"]!r}')
    return [_events(project, params['environment'])]


def add_source(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_environment_source`: the label and the content hash are read from the object.
    With `more`, each object named becomes a source of its own, as if added singly; where one is
    refused none is added, as with any step refused part way, and the refusal names each."""
    _a_persons_to_change(project, params['environment'], params['event'])
    from .ops_specify_names import no_unit, of_event, questioned, same_table  # they read this

    with core_refusals():
        event = project[params['environment']].event(params['event'])
    more = [name.strip() for name in params['more'].splitlines() if name.strip()]
    names = list(dict.fromkeys([params['source'], *more]))
    if len(names) == 1:
        _add_one(project, params, event, names[0], params['data_unit'])
    else:
        # the unit is of those that state none; where all state one, each says so itself
        silent = [name for name in names if name in project and no_unit(project[name])]
        wrong: dict[str, ProtocolError] = {}
        for name in names:
            try:
                _add_one(project, params, event, name,
                         params['data_unit'] if name in silent or not silent else '')
            except ProtocolError as error:
                wrong[name] = error
        if wrong:
            raise _none_added(names, wrong)
    alike = [each for each in of_event(project, params['environment'], params['event'])
             if each[0] in names]
    asked = [row for name in names for view in questioned(project, name, event['kind'])
             for row in view['rows']]
    added = [v.reading(f'{len(names)} sources added', [
        v.row(name, f'Added as {params["source_class"]}', None, 'info') for name in names])
    ] if len(names) > 1 else []
    return [_events(project, params['environment']), *added, *same_table(alike),
            *([v.reading('Look at this', asked)] if asked else [])]


def _add_one(project: Any, params: Mapping[str, Any], event: Mapping[str, Any], name: str,
             data_unit: str) -> None:
    """Make one object a source of the event, with what the form states of it."""
    from . import projects  # it reads the operations
    from .ops_specify_names import unit_given  # it reads this

    who = _who_chose(params, ('source_class', 'weight', 'uncertainty_db', 'unit', 'origin',
                              'data_unit'))
    if name not in project:
        raise refused(f'the project has no object {name!r}', detail=of_param('more'))
    if projects.kind_of(project[name]) not in SOURCE.kinds:
        raise refused(f'{name} is of a kind no event takes as a source', detail=of_param('more'))
    if any(each['object'] == name for each in event['sources']):
        with core_refusals():
            raise Needs(f'{name!r} is already a source of {params["event"]!r}',
                        'source' if name == params['source'] else 'more')
    stated = unit_given(project, name, data_unit)
    with core_refusals():
        project.add_source(params['environment'], params['event'], name,
                           params['source_class'], params['weight'], params['uncertainty_db'],
                           {'class': who['source_class'], 'weight': who['weight'],
                            'uncertainty_db': who['uncertainty_db'], 'unit': who['unit'],
                            'label': who['origin']},
                           params['unit'], params['origin'])
    if stated:
        _edited(project, params['environment'], 'unit_of_values', params['event'],
                name, stated['data_unit'], who['data_unit'])


def _none_added(names: Sequence[str], wrong: Mapping[str, ProtocolError]) -> ProtocolError:
    """The refusal of several sources added at once: each one refused, with why, and the rest."""
    fine = [name for name in names if name not in wrong]
    said = '. '.join(f'{name}: {error.message}' for name, error in wrong.items())
    rest = (f'. Nothing is wrong with {", ".join(fine)}: leave out what was refused, or put it '
            'right, and add again') if fine else ''
    params = {error.detail['param'] for error in wrong.values()
              if error.detail and 'param' in error.detail}
    return refused(f'no source was added, for {len(wrong)} of the {len(names)} cannot be. '
                   f'{said}{rest}', detail=of_param(*params) if len(params) == 1 else None)


def set_origin(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_source_origin`: an edit of the event, kept with who stated it. The steps done
    since read the same values, so none is to be done again."""
    _a_persons_to_change(project, params['environment'], params['event'])
    if not params['origin']:
        raise bad_request('say whether the source is measured or simulated', of_param('origin'))
    if getattr(project.get(params['name']), 'source', None):
        raise refused(f'{params["name"]} says itself whether it is measured or simulated, so no '
                      'origin is stated of it')
    _edited(project, params['environment'], 'origin_of', params['event'], params['name'],
            params['origin'], _who_chose(params, ('origin',))['origin'])
    # of a revision that is issued it says what the revision itself does
    said = [each for record in project.values() if isinstance(record, DerivationRecord)
            and record.aliases.get(record.environment, record.environment) == params['environment']
            for each in origin_since(record, project)
            if each.startswith(f'The origin of {params["name"]} was')]
    return [_events(project, params['environment']),
            *([v.reading('Issued Before', [v.row('Issued before', each, None, 'warn')
                                           for each in said])] if said else [])]


def remove_source(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.remove_environment_source`: the object itself stays in the project."""
    _a_persons_to_change(project, params['environment'], params['event'])
    _edited(project, params['environment'], 'remove_source', params['event'], params['name'])
    _said_who_removed(project, f'the source {params["name"]!r} of {params["event"]!r}')
    return [_events(project, params['environment'])]


#: the answers to a source whose object changed since it was added, in words
CHANGED_SOURCE = {'changed': 'Use the changed file', 'recorded': 'Keep the recorded one'}
ANSWER_CHANGED = 'project.answer_changed_source'


def offers_of(derivation: str, found: OpenFinding, held: Sequence[OpenFinding] = ()
              ) -> list[dict[str, Any]]:
    """What a screen can offer beside a finding as one press: a label, the operation and its
    params, to which it adds `by`, who presses it. Only a changed source has any; one finding
    that stands for several, those `held` (`stale_together`), has those of each source. Once a
    step has read the changed file, only using it is offered."""
    if found.kind == 'kept_source_read':
        return [{'label': CHANGED_SOURCE['changed'], 'operation': ANSWER_CHANGED,
                 'params': {'derivation': derivation, 'source': found.about, 'use': 'changed'}}]
    sources = [each.about for each in (held if found.kind == KIND else (found,))
               if each.kind == 'source_changed']
    return [{'label': label + (f': {source}' if len(sources) > 1 else ''),
             'operation': ANSWER_CHANGED,
             'params': {'derivation': derivation, 'source': source, 'use': use}}
            for source in sources for use, label in CHANGED_SOURCE.items()]


def opens_of(derivation: str, record: DerivationRecord, found: OpenFinding, kind: str = ''
             ) -> list[dict[str, Any]]:
    """The forms of other stages that a finding's advice names, for a screen to open as links: a
    label, the operation, its stage and what the form starts with. A profile its limit is too
    uneven for names Octave Bands, on the first spectrum the limit was taken over, a check that was
    not made names Check Feasibility, on the specification, a record nobody screened names what
    screens one for the `kind` of event, and what a component's records were mapped from names
    Derive for a Component, on its environment, or Derive Single-Axis Specifications on that of one
    axis."""
    if found.kind == 'mapped_since':
        op, stage = ('project.derive_single_axis', 'combine') if 'Single-Axis' in found.action else (
            'project.derive_for_component', 'sources')
        return [{'label': _op_title(op), 'operation': op, 'stage': stage,
                 'params': {'environment': record.aliases.get(record.environment,
                                                              record.environment)}}]
    if found.kind == 'no_check':
        return [{'label': _op_title('project.check_feasibility'),
                 'operation': 'project.check_feasibility', 'stage': 'check_issue',
                 'params': {'derivation': derivation, 'specification': found.about}}]
    if found.kind == 'not_screened' and found.about:
        screens = 'project.screen_shocks' if kind == 'shock' else 'project.screen_data'
        return [{'label': _op_title(screens), 'operation': screens, 'stage': 'screen',
                 'params': {'derivation': derivation, 'source': found.about}}]
    if found.kind != 'profile_overshoot' or found.step is None:
        return []
    limits = [entry['record'] for entry in record.steps[found.step].get('quality', ())
              for each in entry.get('findings', ())
              if each['kind'] == found.kind and 'smooth_limit' in each['actions']]
    if not limits:
        return []
    behind = [entry['name'] for step in record.steps[:found.step] for entry in step['reads']
              if limits[0] in [made['name'] for made in step['produced']]]
    return [{'label': _op_title('project.octave_bands'), 'operation': 'project.octave_bands',
             'stage': 'reduce',
             'params': {'derivation': derivation, 'spectrum': (behind or limits)[0]}}]


def field_of(record: DerivationRecord, found: OpenFinding) -> dict[str, Any] | None:
    """The one field that clears a finding when its step is done again: the step, counted from 1,
    its operation and the param, named as an error names one (`of_param`). None where no one
    field does."""
    param = field_cleared(found.kind)
    if not param or found.step is None or param not in record.steps[found.step]['params']:
        return None
    return {'step': found.step + 1, 'operation': record.steps[found.step]['operation'],
            **of_param(param)}


def answer_changed_source(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.answer_changed_source`: a person says what is right of a source that changed since
    it was added. The changed one is named in the event as it is now, and the steps that used the
    other are to be done again. The recorded one is kept by accepting the change, and with it that
    the steps rest on what was recorded, where nothing else they read changed."""
    agent, name, source = acting.agent(), params['derivation'], params['source']
    if agent is not None:
        raise refused(f'which content of a source is right is a person\'s to say; agent "{agent}" '
                      'may not', 'person_only')
    with core_refusals():
        by = named(params['by'], 'say who chooses')
    record = project[name]
    found = next((each for each in _open_now(project, project[name])
                  if each.about == source and (each.kind == 'source_changed' or (
                      each.kind == 'kept_source_read' and params['use'] == 'changed'))), None)
    if found is None:
        raise refused(f'{source} is not a source of {record.event} that changed since it was '
                      'added, or its change is accepted already', detail=of_param('source'))
    if params['use'] == 'changed':
        with core_refusals():
            project.take_changed_source(
                record.aliases.get(record.environment, record.environment), record.event, source,
                {'by': 'person', 'name': by})
    else:
        then = record.inputs()
        moved = {record.aliases.get(each, each)
                 for each, sha256 in record.current_inputs(project).items()
                 if sha256 != then[each]}
        rests = [each for each in _open_now(project, project[name]) if each.kind == 'input_changed'
                 and moved == {source}]
        text = params['text'].strip() or f'{CHANGED_SOURCE["recorded"]}.'
        for each in (found, *rests):
            _edited(project, name, 'accept', each.finding, params['by'], text,
                    of=named_content(project, each.finding), found_in=each.of)
    left = [[STAGE_LABELS[each.stage], each.words, each.clearing]
            for each in _open_now(project, project[name])]
    return [v.reading(f'{source}, changed', [v.row(
                'Chosen', f'{CHANGED_SOURCE[params["use"]]}, by {params["by"].strip()}', None,
                'info')]),
            v.table('Still open', ('Stage', 'Finding', 'What clears it'), left)]


def _revision_now(life: Environment, revision: Mapping[str, Any], project: Any) -> str:
    """Where an issued revision stands: superseded, changed since, or as issued."""
    later = life.superseded_by(revision)
    said = [] if later is None else [f'Superseded by revision {later}']
    record = project.get(revision['record'])
    since = since_issue(record, project) if isinstance(record, DerivationRecord) else []
    return '; '.join([*said, *life.issued_state(revision, project),
                      *since_said(since), *origin_since(record, project)]) or 'As issued'


def _sources_said(project: Any, life: Environment, event: str, listed: int) -> str:
    """How many sources an event lists and, where the last revision issued of it read fewer, how
    many it did, which is what its sheet counts."""
    of = [(revision, project.get(revision['record'])) for each in life.specifications
          if each['event'] == event for revision in each['revisions'][-1:]]
    if not of:
        return str(listed)
    revision, record = max(of, key=lambda each: each[0]['at'])
    if not isinstance(record, DerivationRecord) or record.specification is None:
        return str(listed)
    unread = sources_unread(project, record, life.event(event), revision['specification'])
    return str(listed) if len(unread) in (0, listed) else \
        f'{listed}, {listed - len(unread)} read by revision {revision["revision"]}'


@nothing_changes()
def plan(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.plan_specifications`: what the environment will issue, a row per event, and
    what it has issued, a row per revision, with whether the specification is still as issued."""
    name = params['environment']
    life = project[name]
    coming = [[each['event'], each['form'][0].upper() + each['form'][1:],
               f'{each["total_s"]:g}', _sources_said(project, life, each['event'], each['sources']),
               ', '.join(f'{spec} revision {revision}' for spec, revision in each['issued']),
               each['status'], each['needs']] for each in life.plan(project)]
    issued = []
    for each in life.specifications:
        for revision in each['revisions']:
            issued.append([each['name'], each['event'], revision['revision'],
                           revision['specification'], revision['record'], revision['by'],
                           when_said(revision['at']),
                           _revision_now(life, revision, project)])
    return [v.table(f'What {name} issues', ('Event', 'Specified as', 'Total [s]', 'Sources',
                                           'Issued', 'Status', 'Needs'), coming),
            v.table(f'Issued from {name}', ('Specification', 'Event', 'Revision', 'Object',
                                            'Derivation', 'Issued by', 'At', 'Now'), issued)]


# ---- the derivation -------------------------------------------------------------------------


def _who(chosen: Mapping[str, Any]) -> str:
    unnamed = chosen['by'] == 'person' and not chosen.get('name')
    said = PERSON if unnamed else chosen['by'] + (
        f' {chosen["name"]}' if chosen.get('name') else '')
    return said + (f', approved by {chosen["approved_by"]}' if chosen.get('approved_by') else '') + (
        f', inside {chosen["policy"]}' if chosen.get('policy') else '')


def _noted(step: Mapping[str, Any]) -> str:
    """A step's note, after who recorded it where the record says."""
    if 'recorded_by' not in step:
        return step['note']
    said = f'{"Recorded by hand" if step.get("by_hand") else "Run"} by {_who(step["recorded_by"])}'
    return f'{said}. {step["note"]}'.strip()


def _steps(name: str, record: DerivationRecord) -> dict[str, Any]:
    rows = [[str(k + 1), STAGE_LABELS[step['stage']], _op_title(step['operation']),
             ', '.join(entry['name'] for entry in step['reads']),
             ', '.join(entry['name'] for entry in step['produced']),
             ', '.join(f'{param_label(step["operation"], param)} ({_who(chosen)})'
                       for param, chosen in step['chosen'].items()
                       if chosen['by'] != 'default'), _noted(step)]
            for k, step in enumerate(record.steps)]
    return v.table(f'{name}, {record.describe()}',
                   ('Step', 'Stage', 'Operation', 'Read', 'Made', 'Chosen', 'Note'), rows)


def start_derivation(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.start_derivation`: an open record for an event, or for the next revision of
    one issued from it. Who starts one from a record that is not as issued is kept: an agent is
    named as itself, whatever it sends."""
    agent = acting.agent()
    asked = params['steps_kept'].strip()
    typed = [f'Steps kept, {asked}'] if asked.lower() not in ('', 'all') else []
    typed += [f'Started by, {params["by"].strip()}'] if params['by'].strip() else []
    if typed and not params['revises']:
        raise bad_request(f'{" and ".join(typed)}: that is of the next revision of an issued '
                          'derivation, and none is named. Name it under Next revision of, or '
                          'leave it out', of_param('revises'))
    by = params['by'].strip() or None if agent is None else choice('agent', agent)
    keep: Any = 0
    if params['revises'] and asked.lower() != 'none':
        many = len(project[params['revises']].steps)
        keep = list(range(many)) if asked.lower() in ('', 'all') else [
            k - 1 for k in parse_id_runs(asked, 'a step', None)]
        if any(not 0 <= k < many for k in keep):
            raise bad_request(f'{params["revises"]} has steps 1 to {many}; Steps kept says {asked}')
    with core_refusals():
        added = project.start_derivation(params['environment'], params['event'],
                                         params['name'].strip() or None,
                                         params['revises'] or None, keep, by)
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


def _in_si(project: Any, op_id: str, given: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    """The values of a step recorded by hand as a record holds them, in SI, and what each was
    understood as: typed for an operation, they are in the units its own form reads them in."""
    from .server import _typed_on

    op = _named_operation(op_id)
    if op is None:
        return dict(given), ''
    typed_in = {key: value for key, value in given.items()
                if isinstance(value, (int, float, str)) and not isinstance(value, bool)}
    held = replace(op, params=tuple(param for param in op.params if param.name in typed_in))
    typed = typed_units.Typed(held, typed_in, project, display_units.words_system().name)
    values = Resolved(typed.given, typed.given)
    values = typed.into_si(values, _typed_on(project, held, values))
    out = {**given, **values}
    return out, typed_units.saying(held, typed, typed_units.noted, out)


def append_step(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.add_derivation_step`: a step recorded by hand, for work no operation recorded
    itself.

    A person may say in `chosen` who chose each value; what it leaves out was chosen by whoever
    records the step. An agent has no say: every value it sends is its own choice, so that none
    passes for a default nobody looked at, or for a person's. The step says it was recorded by
    hand, and by whom, and stands in for no operation's own; the workspace's operations record
    themselves, so nobody records one of those by hand. With `run` the operation named is run
    now with the parameters given, and what it makes is what the step made."""
    from . import agent_levels, levels_lowered
    from .exports import named_in
    from .ops_specify_tailor import keeps_notches  # they read this module

    given, note = _in_si(project, params['operation'].strip(), _json(params['params'], 'params'))
    said = _json(params['chosen'], 'chosen')
    agent = acting.agent()
    if _records_itself(op_id := params['operation'].strip()):
        if agent is not None and agent_levels.OPERATIONS.get(op_id) is agent_levels.PERSON_ONLY:
            raise refused(f'{_op_title(op_id)} is a person\'s alone, and records itself when they '
                          f'run it. {agent_levels.instead(op_id)}', 'person_only',
                          of_param('operation'))
        raise refused(f'{_op_title(op_id)} records itself when it runs: run it, or name the work '
                      'done by hand otherwise', detail=of_param('operation'))
    if agent is not None:
        for name, by in said.items():
            if by not in ('agent', {'by': 'agent'}, choice('agent', agent)):
                raise refused(f'agent "{agent}" may not say who chose {name}: every value it '
                              'sends is recorded as its own choice', 'person_only')
        said = {}
    reads: list[Any] = _named(project, params['reads'])
    produced = _named(project, params['produced'])
    # what it was given to work on is not always what the step says it read
    kept_notches = keeps_notches(project, params['operation'].strip(), [
        *reads, *produced, *(named_in(project, given) if params['run'] else ())])
    moved = levels_lowered.watched(project, params['derivation'], op_id, params['stage'], [
        *reads, *(named_in(project, given) if params['run'] else ())])
    if params['run']:
        reads, produced = _run_for(project, params, given, reads)
    kept_notches(produced)
    was_read = {each if isinstance(each, str) else each['name'] for each in reads}
    with core_refusals():
        try:
            project.append_step(params['derivation'], params['stage'], params['operation'], given,
                                {**chosen_by(given, given), **said}, reads, produced,
                                ' '.join(filter(None, (params['note'], note))),
                                quality=[each for each in moved(produced)
                                         if each['record'] in was_read],
                                by_hand=True, recorded_by=chosen_by(['it'], ['it'])['it'])
        except TypeError as error:
            raise bad_request(str(error)) from None
    return [_steps(params['derivation'], project[params['derivation']])]


def _run_for(project: Any, params: Mapping[str, Any], given: Mapping[str, Any],
             reads: Sequence[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Run the operation a step names for it: (what it read, as it was then; what it made or
    changed where it stood). What it read is what was named, or what its parameters name."""
    if params['produced'].strip():
        raise bad_request('the operation is run for this step, and what it makes is what the step '
                          'made: leave Made blank', of_param('produced'))
    named = params['operation'].strip()
    if why := cannot_run(project, named, given):
        raise refused(f'the step cannot be run: {why}. Leave Run it now off to record '
                      'work done by hand', detail=of_param('run'))
    record = project[params['derivation']]
    if record.frozen:
        raise refused(f'{params["derivation"]} was issued as revision {record.revision} and takes '
                      'no more steps; start the next revision from it')
    lines = {line.strip() for value in given.values() if isinstance(value, str)
             for line in value.split('\n')}
    names = list(reads) or [name for name in project if name in lines]
    read = [{'name': name, 'sha256': content_hash(project[name]),
             'label': getattr(project[name], 'source', None)} for name in names]
    before = set(project)
    run_operation(project, named, given)
    op = _named_operation(named)
    if op is not None and not op.edits:
        # one that changes nothing may still leave on its source how it was read, an averaging
        for each in read:
            each['sha256'] = content_hash(project[each['name']])
    return read, [*(each['name'] for each in read if each['name'] in project
                    and content_hash(project[each['name']]) != each['sha256']),
                  *(name for name in project if name not in before)]


def as_the_last(project: Any, record: DerivationRecord, specification: str = '',
                revises: str = '') -> str:
    """The revision an issue would repeat, "Bracket Vibration, revision A": the specification it
    issues holds what that one holds, and every step was run with the same values, so its time on
    test, its margins and its limits are the same too. '' for one that says anything new."""
    from hertzforge.project import _ISSUED_KINDS

    life = project.get(record.environment)
    if record.frozen or not isinstance(life, Environment):
        return ''
    entry = life.entry_of(record.supersedes) if record.supersedes is not None else next(
        (each for each in life.specifications if each['name'] == revises), None)
    before = None if entry is None else project.get(entry['revisions'][-1]['record'])
    if not isinstance(before, DerivationRecord) or before.specification is None \
            or since_issue(before, project) or origin_since(before, project):    # a new revision of the same steps settles that
        return ''
    ends = [specification] if specification else [
        each.name for each in ends_of_chain(project, record, _ISSUED_KINDS)]
    if len(ends) != 1 or ends[0] not in project \
            or content_hash(project[ends[0]]) != before.specification['sha256']:
        return ''

    def run(of: DerivationRecord) -> list[tuple[str, Any]]:
        # objects are compared by what they hold, above, and may be called something else
        named = {entry['name'] for step in of.steps for key in ('reads', 'produced')
                 for entry in step[key]}
        return [(step['operation'], {key: value for key, value in step['params'].items()
                                     if key != 'derivation'
                                     and not (isinstance(value, str) and value in named)})
                for step in of.steps]

    assert entry is not None
    return (f'{entry["name"]}, revision {entry["revisions"][-1]["revision"]}'
            if run(before) == run(record) else '')


def other_name(by: str, at_station: str) -> list[dict]:
    """What is said of a signature under a name other than the person at the station's."""
    return [v.row('Name differs', f'Signed as {by}, and the person at this station is '
                  f'{at_station}. Both names are kept', None, 'warn')] if at_station else []


def _chosen_words(record: DerivationRecord, steps: Iterable[tuple[int, str]],
                  values: Iterable[tuple[str, str]] = ()) -> list[str]:
    """What an agent chose in a derivation's steps and of an event and its sources, each in words."""
    return [f'{param if param == WHOLE_STEP else param_label(record.steps[k]["operation"], param)}'
            f' in step {k + 1}' for k, param in steps] + [
        f'{re.sub("_(s|db)$", "", value).replace("_", " ")} of {of}' for of, value in values]


def issue(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.issue_derivation`: freeze the record as the next revision and list the specification
    under its environment. A person's act: an agent is refused here as well as by its level."""
    from hertzforge.project import _ISSUED_KINDS

    from .ops_specify_check import in_force  # it reads this module

    agent = acting.agent()
    if agent is not None:
        raise refused(f'issuing a revision is a person\'s alone; agent "{agent}" may not',
                      'person_only')
    name, by = params['derivation'], params['by'].strip()
    record = project[name]
    life = project.get(record.environment)
    waiting = _chosen_words(record, record.unapproved(), life.unapproved(record.event) if isinstance(
        life, Environment) and any(each['name'] == record.event for each in life.events) else ())
    ends = ends_of_chain(project, record, _ISSUED_KINDS)
    for each in agent_waiting(project, record, params['specification'] or (
            ends[0].name if len(ends) == 1 else None)):
        waiting += [f'{said} of {each.derivation}' for said in _chosen_words(each.record, each.steps)]
        waiting += [f'{said}, which {each.derivation} is of'
                    for said in _chosen_words(each.record, (), each.values)]
    if waiting and not params['approve_agent']:
        raise refused('an agent chose ' + ', '.join(waiting)
            + '; look at each, and approve them to issue')
    called, revises = params['name'].strip(), params['revises'].strip()
    if isinstance(life, Environment) and record.supersedes is None and not called and not revises:
        there = in_force(life, record.event)
        if there:
            said = ' and '.join(f'{each["name"]} revision {each["revisions"][-1]["revision"]}'
                                for each in there)
            raise refused(f'{record.event} has {said} in force. Say under Revises which one this '
                          'is the next revision of, or give it a name of its own under Name',
                          detail=of_param('revises', 'name'))
    now_open = _open_now(project, record)
    # what blocks is told first, by the issue itself
    blocked = any(each.severity == 'blocks' for each in now_open)
    looks = [] if blocked else [
        each.words for each in now_open if each.severity == 'look']
    if looks and not params['with_open'] and not record.frozen:
        many = len(looks)
        raise refused(f'{count_of(many, "finding")} to look at {"is" if many == 1 else "are"} '
                      f'open: {"; ".join(looks[:5])}{"; and more" if many > 5 else ""}. Settle or '
                      'accept each, or tick Issue with these open',
                      detail=of_param('with_open'))
    same = '' if params['unchanged'] or blocked else as_the_last(project, record, params['specification'],
                                                      revises)
    if same:
        raise refused(f'nothing was changed since {same}: the specification and every value are '
                      'the same. Change what the revision is for, or tick Issue it though nothing '
                      'was changed', detail=of_param('unchanged'))
    with core_refusals():
        project.issue_derivation(name, by, params['specification'] or None,
                                 approve_agent=params['approve_agent'],
                                 earlier=params['earlier'], called=called, revises=revises,
                                 name_with_revision=True, at_station=acting.at_station())
    from .ops_specify_revisions import compared  # it reads this module

    held = project[name].issued
    said = other_name(held['by'], held.get('at_station', ''))
    issued = next((each['object'] for each in project[record.aliases.get(
        record.environment, record.environment)].issues(project) if each['derivation'] == name), None)
    return [*([v.reading('To Look At', said)] if said else []),
            *(compared(project, issued)[1] if issued else []), _steps(name, project[name]),
            *plan(project, {'environment': record.environment})]


def _asked_for(project: Any, record: DerivationRecord, found: Sequence[OpenFinding], asked: str
           ) -> str:
    """The name of the finding a person asked for, by that name, by its Id or by its words as
    they are shown, which leave out what the name says of the content it is accepted of. Words
    more than one open finding has are refused: which is meant is the person's to say."""
    from .ops_specify_redo import out_of_date  # it reads this module

    shown, _held = together(found, out_of_date(project, record, found))
    one = next((each for each in (*shown, *found) if asked in (each.finding, each.id)), None)
    if one is not None or not asked or record.frozen:
        return asked if one is None else one.finding
    with names_said.kept(lambda: names_said.of_project(project)):
        # as it was said, or as it is read in the units shown
        alike = [each.finding for each in shown if asked in (
            each.words, display_units.as_shown(each.words))]
    alike = alike or raised_as(project, record, asked, *_life_now(project, record))
    if len(alike) > 1:
        raise refused(f'{count_of(len(alike), "finding")} read "{asked}": accept the one that is '
                      'meant from the list of Open Findings, or by its Id there')
    return alike[0] if alike else asked


def _is_there(project: Any, record: DerivationRecord, finding: str) -> None:
    """Refuse the acceptance of a finding nothing raised: a name typed wrong would be kept as
    accepted while the finding itself stays open. What is blank, and an issued record, the record
    refuses itself."""
    if not finding or record.frozen:
        return
    life, event = _life_now(project, record)
    if is_raised(project, record, finding, life, event):
        return
    near = get_close_matches(finding, [each.words for each in open_findings(
        project, record, life, event)], 1, 0.6)
    raise refused(f'nothing in this derivation raised the finding "{finding}", so there is nothing '
                  'to accept' + (f'. Is it "{near[0]}" that is meant?' if near else
                                 '; accept one by its name as Open Findings gives it'))


def _life_now(project: Any, record: DerivationRecord
              ) -> tuple[Environment | None, dict[str, Any] | None]:
    """The environment of a derivation, and its event as it is now; None for one that is gone."""
    life = project.get(record.aliases.get(record.environment, record.environment))
    life = life if isinstance(life, Environment) else None
    event = None if life is None else next(
        (each for each in life.events if each['name'] == record.event), None)
    return life, event


def _open_now(project: Any, record: DerivationRecord) -> list[OpenFinding]:
    """What is open in a derivation, against its event as it is now."""
    return open_findings(project, record, *_life_now(project, record))


def accept(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.accept_derivation_finding`: a person accepts a finding or a condition by name, in
    their own words, in the record. A person's act, as issuing is: an agent is refused here as
    well as by its level."""
    from .ops_specify_redo import out_of_date  # it reads this module

    agent = acting.agent()
    if agent is not None:
        raise refused(f'accepting a finding is a person\'s alone; agent "{agent}" may not',
                      'person_only')
    name = params['derivation']
    record = project[name]
    found = _open_now(project, record)
    runs = out_of_date(project, record, found)
    asked = [line.strip() for line in params['finding'].split('\n') if line.strip()]
    wanted = list(dict.fromkeys(each for one in asked or [''] for each in members(
        found, _asked_for(project, record, found, one), runs)))
    stands = next((each for each in found if each.finding in wanted and not each.accepts), None)
    if stands is not None:
        raise refused(f'{stands.words}: nobody can accept this. {stands.why_not} '
                      f'{stands.action}')
    there = {each.finding for each in found}
    for finding in wanted:
        if finding not in there:        # what is open is raised: asking again reads every step
            _is_there(project, record, finding)
    for finding in wanted:
        _edited(project, name, 'accept', finding, params['by'], params['text'],
                of=named_content(project, finding),
                found_in=next((each.of for each in found if each.finding == finding), ()))
    void = void_acceptances(record, project, *_life_now(project, record))
    rows = [[unmarked(each['finding']), each['by'],
             when_said(each['at']) + (f', for revision {each["carried_from"]}'
                           if each.get('carried_from') else ''), each['text'],
             next((f'No longer holds: {one["why"]}' for one in void
                   if one == {**each, 'why': one['why']}), 'Holds')]
            for each in record.acceptances]
    return [v.table(f'Accepted in {name}, {record.describe()}',
                    ('Finding', 'Accepted by', 'At', 'In their words', 'Now'), rows)]


def confirm_brought_in(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.confirm_brought_in`: a person confirms what an object an agent imported says a
    person did: a signature, an acceptance, an approval, an issued revision, the checks of a
    model. An agent is refused here as well as by its level."""
    agent = acting.agent()
    if agent is not None:
        raise refused(f'confirming what an import brought is a person\'s act; agent "{agent}" may '
                      'not', 'person_only')
    name = params['object']
    names = with_it(project, name) if params['whole_file'] and waits(project[name]) else [name]
    with core_refusals():
        for each in names:
            confirm(project[each], params['by'])
    done = project[name].brought['confirmed']
    return [v.reading(name, [
        v.row('Confirmed by', f'{done["by"]}, {when_said(done["at"])}', None, 'info'),
        *([v.row('Confirmed', ', '.join(names), None, 'info')] if len(names) > 1 else []),
        v.row('Content, SHA-256', done['sha256'], None, 'info'),
        v.row('Import', says(project[name]), None, 'info'),
        v.row('What this means', 'What it says a person did holds from now on, on your word: '
              f'{ON_ITS_WORD}', None, 'info')])]


def replay_record(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.replay_derivation`: the recorded operations run again on copies, and
    whether each gave what was recorded: to the bit, within the tolerance, not, or that the
    record holds too little to say. Nothing in the project changes."""
    name = params['derivation']
    record = project[name]
    from . import band_ends

    bar = op_progress.Passed(len(record.steps))
    with core_refusals(), band_ends.asked() as asked:
        said = op_progress.running_with(bar.within, partial(
            replay, project, record, tolerance=params['tolerance'], progress=bar.at))
    older = {k: words for k, names in asked.items()
             if (words := band_ends.before_the_rule(project, record, k, list(names)))}
    hand = said['by_hand']
    all_by_hand = hand == len(said['steps']) and hand > 0
    result = ('There is nothing to replay: the derivation has no steps' if not said['steps'] else
              'No step was run again' if all_by_hand else
              'Every step ran again, and none of them made an object to compare'
              if said['matches'] and not any(each['produced'] for each in said['steps']) else
              'Every step gave what was recorded, to the bit' if said['identical'] else
              f'Every step gave what was recorded within {said["tolerance"]:.3g}, relative'
              if said['matches'] else 'It cannot be confirmed by an agent: it has a step only a '
              'person may take' if _unconfirmed_only(said) and any(
                  each['person_only'] for each in said['steps']) else
              'It cannot be confirmed: nothing was found to differ, and '
              'the record does not hold enough to say it is the same'
              if _unconfirmed_only(said) else
              f'The sources changed since issue: {"; ".join(said["sources_changed"])}'
              if said['sources_changed'] and _nothing_else(said) else
              'It does not give what was recorded')
    if hand:
        result += f'. {count_of(hand, "step")} recorded by hand {"was" if hand == 1 else "were"} not replayed'
    rows = [v.row('Result', result, None, 'pass' if said['matches'] else
                  'info' if all_by_hand or not said['steps'] else 'warn')]
    if not record.intact:
        rows.append(v.row('Record', 'It was changed after it was issued', None, 'warn'))
    apart = list(dict.fromkeys(each for step in said['steps'] for each in step['life']))
    if said['matches'] and said['sources_changed']:
        # what it gives is what was recorded, and what it rests on is still not what it was
        rows.append(v.row('Changed since issue', '; '.join(said['sources_changed']), None, 'warn'))
    for what, label in (('new', 'Found now and not at issue'),
                        ('gone', 'Found at issue and not now')):
        if since := (said['findings'] or {}).get(what):
            rows.append(v.row(label, '; '.join(since), None, 'warn'))
    if apart:
        rows.append(v.row('Service life', '; '.join(apart), None, 'warn'))
    rows += [v.row('Rule changed', f'Step {k + 1}. {words}', None, 'warn')
             for k, words in older.items()]
    versions = sorted({step['software'] for step in record.steps} - {said['software']})
    if versions:
        rows.append(v.row('Version', f'Recorded with {", ".join(versions)} and run with '
                                     f'{said["software"]}', None, 'info'))
    inputs = [[each['name'] if each['now_called'] == each['name'] else
               f'{each["name"]}, now called {each["now_called"]}', _now(each), _largest([each]),
               each['recorded'], each['found'] or ''] for each in said['inputs']]
    links = {(each['name'], each['recorded'] or '', each['found'] or ''): None
             for step in said['steps'] for each in step['linked']}
    beside = [] if not links else [v.table(
        'Linked objects not as recorded', ('Object', 'Recorded SHA-256', 'SHA-256 now'),
        [list(each) for each in links])]
    steps = [[str(each['step'] + 1), STAGE_LABELS[each['stage']], _op_title(each['operation']),
              STATUS[each['status']], _largest(each['produced']),
              '. '.join(filter(None, (replay_words.why(each['why'], _op_title),
                                      older.get(each['step'])))),
              ', '.join(made['name'] for made in each['produced']
                        if made['verdict'] == DIFFERS)]
             for each in said['steps']]
    return [v.reading(f'{name} run again', rows),
            v.table('Inputs', ('Object', 'Now', 'Largest relative difference',
                               'Recorded SHA-256', 'SHA-256 now'), inputs), *beside,
            v.table('Steps', ('Step', 'Stage', 'Operation', 'Result',
                              'Largest relative difference', 'Why', 'Not as recorded'), steps)]


def _nothing_else(said: Mapping[str, Any]) -> bool:
    """Whether every step of an issued record that a replay could not match is one its changed
    sources reach."""
    return {step['status'] for step in said['steps']} <= {
        IDENTICAL, WITHIN, 'not_compared', IN_PLACE, SOURCES_CHANGED, 'not_run', BY_HAND}


def _unconfirmed_only(said: Mapping[str, Any]) -> bool:
    """Whether a replay that does not match found nothing that differs or failed."""
    found = {*(each['verdict'] for each in said['inputs']),
             *(each['status'] for each in said['steps'])}
    return UNCONFIRMED in found and found <= {
        IDENTICAL, WITHIN, UNCONFIRMED, 'not_compared', BY_HAND}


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
        return f'Cannot confirm: {replay_words.why("; ".join(each["where"]), _op_title)}'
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
#: kinds with a power spectral density in what is specified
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
                Offered('project.import_files'), Offered('project.same_channels'),
                Offered('project.set_source_origin'),
                Offered('project.remove_environment_source'), Offered(ANSWER_CHANGED),
                Offered('project.new_environment'),
                # what a specification is for, and the channels read (`ops_specify_component`)
                Offered('project.declare_component'), Offered('project.state_stood'),
                Offered('project.declare_region'),
                # how the component is reached from the gauges (`ops_specify_map`)
                Offered('project.make_component_map'),
                Offered('project.compare_component_routes'),
                Offered('project.check_component_map'),
                # the component's own environment (`ops_specify_derive_component`)
                Offered('project.derive_for_component'),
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
              Offered('project.workmanship_floor', _DENSITY),
              _BY_HAND),
    'margin_duration': (Offered('project.fatigue', (*_DENSITY, 'replication')),
                        Offered('project.scale_specification', _DENSITY),
                        # combining, shaping and margins for a random event
                        Offered('project.add_margin', _DENSITY),
                        Offered('project.set_test_duration', _DENSITY),
                        Offered('project.set_number_of_shocks', ('shock',)),
                        _BY_HAND),
    'check_issue': (Offered('project.plan_specifications'),
                    Offered('project.compare_revisions'),
                    # the tolerance, which a profile has by default
                    Offered('project.set_tolerance', _DENSITY),
                    Offered('project.replay_derivation'),
                    Offered('project.bring_up_to_date'),
                    Offered('project.remove_derivation_step'), Offered('project.undo_last_step'),
                    Offered('project.drive_prediction', _DENSITY),
                    Offered('project.notch_prediction', _DENSITY),
                    # tailoring to an article model, and the test series (`ops_specify_tailor`)
                    Offered('project.import_article_model', _DENSITY),
                    Offered('project.set_model_ledger', _DENSITY),
                    Offered('project.new_tailoring_policy', _DENSITY),
                    Offered('project.tailor_specification', _DENSITY),
                    Offered('project.attach_article_model', _DENSITY),
                    Offered('project.tailor_controls', _DENSITY),
                    Offered('project.tailor_reference', _DENSITY),
                    Offered('project.tailor_levels', _DENSITY),
                    Offered('project.tailor_notches', _DENSITY),
                    Offered('project.tailor_feasibility', _DENSITY),
                    Offered('project.tailor_response', _DENSITY),
                    Offered('project.new_test_series'), Offered('project.add_series_test'),
                    Offered('project.edit_series_test'), Offered('project.remove_series_test'),
                    Offered('project.test_series'), Offered('project.sign_test_series'),
                    Offered('project.build_series_envelope'),
                    Offered('project.check_series_envelope', _DENSITY),
                    Offered('project.series_needs'), Offered('project.pretest_exposure'),
                    Offered('project.write_test_series'), Offered('project.read_test_series'),
                    Offered('project.set_series_terms'),
                    Offered('project.accept_derivation_finding'),
                    Offered('project.confirm_brought_in'),
                    Offered('project.withdraw_acceptance'),
                    Offered('project.sheet_assumptions'),
                    Offered('project.add_assumption'), Offered('project.take_back_assumption'),
                    Offered('project.issue_derivation'), _BY_HAND,
                    # check and issue (service.ops_specify_issue)
                    Offered('project.open_findings'), Offered('project.check_feasibility'),
                    Offered('project.issue_to_random', ('random',)),
                    Offered('project.issue_to_mimo_random', ('random',)),
                    Offered('project.issue_to_mimo_sine'),
                    Offered('project.issue_to_playback', ('replication',)),
                    Offered('project.issue_to_mimo_twr', ('shock', 'replication')),
                    Offered('project.issue_to_mimo_mixed', _DENSITY),
                    Offered('project.issue_to_mimo_shock', ('shock',)),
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
                              Offered('project.reduce_data'),
                              Offered('project.octave_bands', _DENSITY),
                              *STAGE_OPERATIONS['reduce'])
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
        'screen': ('project.propose_shocks', 'project.propose_shocks_of_several',
                   'project.suggest_shock_settings',
                   'project.screen_shocks', 'project.condition_shocks',
                   # marked by hand, on the record itself
                   'project.set_shock', 'project.remove_shock', 'project.detect_shocks'),
        'reduce': ('project.reduce_shocks',),
        # a replication takes the place of a limit and what is shaped from it
        'combine': ('project.limit_shocks', 'project.replicate_shock'),
        'shape': ('project.shape_shock',), 'margin_duration': ('project.margin_shock',),
        'check_issue': ('project.synthesize_shock_pulse',)}.items():
    STAGE_OPERATIONS[_stage] = (*(Offered(op, ('shock',)) for op in _ops),
                                *STAGE_OPERATIONS[_stage])

# swept sine events (`ops_specify_sine`): notched after the margin, which would raise a notch
# cut to hold a response
for _stage, _ops in {
        'reduce': ('project.track_sweep',), 'combine': ('project.limit_sines',), 'shape': ('project.shape_sine',),
        'margin_duration': ('project.margin_sine', 'project.notch_sine',
                            'project.sweep_sine')}.items():
    STAGE_OPERATIONS[_stage] = (*(Offered(op, ('sine',)) for op in _ops),
                                *STAGE_OPERATIONS[_stage])

# several shakers (ops_specify_mimo): a matrix is of the sources, not of the kind of event
STAGE_OPERATIONS['combine'] += (Offered('project.derive_reference_matrix', _DENSITY),
                                Offered('project.derive_limit_rebuild', _DENSITY),
                                Offered('project.reference_from_levels', _DENSITY),
                                # beside the reference: a ceiling at a point, or a level to watch
                                Offered('project.response_limits', _DENSITY),
                                # from the component's records, a test for each of its axes
                                Offered('project.derive_single_axis'))
STAGE_OPERATIONS['shape'] += (Offered('project.derive_table_reference', _DENSITY),)
# a field matrix is mapped to the control points before a reference is derived from it
STAGE_OPERATIONS['reduce'] += (Offered('project.expand_field', _DENSITY),
                               # a matrix, or the time histories of a shock, a sine or a replication
                               Offered('project.map_to_component'),
                               # the tones lifted at the gauges (`ops_specify_map_tones`)
                               Offered('project.map_tones', ('random', 'random_and_tones', 'sine')),
                               Offered('project.take_axis'),
                               # a record taken with nothing in the component's place
                               Offered('project.correct_mass_loading', _DENSITY))
STAGE_OPERATIONS['check_issue'] += (Offered('project.choose_gauges_and_controls', _DENSITY),
                                    Offered('project.preview_lab_test', _DENSITY),
                                    # the component on its own fixture (`ops_specify_component_test`)
                                    Offered('project.compare_component_test', _DENSITY),
                                    Offered('project.write_reference_folder', _DENSITY))

# the allowance for the error of the map a component's records came through, of any kind of event
STAGE_OPERATIONS['margin_duration'] += (Offered('project.add_expansion_allowance'),)

# Add Step stays last wherever it is offered
for _stage, _offers in STAGE_OPERATIONS.items():
    if _BY_HAND in _offers:
        STAGE_OPERATIONS[_stage] = (*(each for each in _offers if each != _BY_HAND), _BY_HAND)

#: what stands in the place of `DONE` for an issued derivation whose event says something else now
INPUTS_CHANGED = 'Inputs changed since issue'
NOT_STARTED, IN_WORK, DONE, NEEDS_A_PERSON = 'Not started', 'In work', 'Done', 'Needs a person'
#: a stage a replication passes by: it plays one record again, so there is no spectrum to make
NOT_NEEDED = 'Not needed'


def offered_at(stage: str, kind: str) -> list[str]:
    """The ids of the operations offered at a stage for a kind of event."""
    return [op for op, kinds in STAGE_OPERATIONS[stage] if kinds is None or kind in kinds]


def _said_of_steps(steps: Sequence[Mapping[str, Any]]) -> str:
    """The steps of one stage in a line: what each ran, and what they made."""
    said = '; '.join(dict.fromkeys(_op_title(step['operation']) for step in steps))
    made = dict.fromkeys(entry['name'] for step in steps for entry in step['produced'])
    return said + (f' made {", ".join(made)}' if made else '')


def _of_a_replication(project: Any, event: Mapping[str, Any], record: DerivationRecord | None,
                      at: Mapping[str, Sequence[Any]]) -> dict[str, str]:
    """What each stage of a replication not begun yet is for, in words: it is screened, and its
    reference is made at Check and issue. A stage it does not need is left out, and one that is
    issued has nothing left to begin."""
    from hertzforge.core.derivation import unscreened_sources

    begins = _op_title('project.replication_reference')
    then = f'{begins}, at {STAGE_LABELS["check_issue"]}'
    out = {}
    unseen = unscreened_sources(project, event, record)
    if record is not None and record.frozen:
        return {'screen': ''} if unseen else {}
    if unseen:
        out['screen'] = (f'Start here: nobody has screened {", ".join(unseen)}, and that blocks the '
                         f'issue. Then make the waveform from the screened copy with {then}')
    if not at['check_issue']:
        out['check_issue'] = (f'{begins} makes the waveform the test plays'
                              + ('. Screen the record first' if unseen else ''))
    return out


def _op_title(op_id: str) -> str:
    """An operation's title; its name as recorded for one nothing serves."""
    try:
        return _operation(op_id).title
    except KeyError:
        return op_id


def became(project: Any, name: str) -> list[tuple[str, dict[str, Any], int]]:
    """What each source of a derivation's event became, for the operations that read sources: the
    object, what the event says of the source it is of, and the number of the step that made it (0
    for the source itself). What Screen, Reduce and Lift Tones leave is still a source; a limit
    over several, and what is shaped from it, is not. The event's own current matrices of its other
    derivations are among them, by what they were made from."""
    from .ops_specify import listed_sources  # it reads this module

    steps, called = project[name].steps, project[name].aliases
    last = {called.get(entry['name'], entry['name']): k + 1 for k, step in enumerate(steps) for entry in step['produced']}
    out = [(made, source, last.get(made, 0))
           for made, source in listed_sources(project, name).items()
           if made not in last
           or steps[last[made] - 1]['stage'] in ('sources', 'screen', 'reduce')
           or steps[last[made] - 1]['operation'] == 'project.lift_tones']
    record = project[name]
    held, life = {made for made, _source, _step in out}, called.get(record.environment,
                                                                    record.environment)
    if any(type(each).__name__ == 'DerivationRecord' and each is not record
           and each.event == record.event for each in project.values()):
        for each in current_matrices(project, life, record.event):
            source = listed_sources(project, each.derivation).get(each.name) \
                if each.derivation and each.derivation != name else None
            # one whose source is a matrix itself would be read beside it
            if source is not None and each.name not in held and each.name not in last \
                    and type(project.get(source['object'])).__name__ != 'Psd':
                out.append((each.name, source, 0))
    return out


def _params_of(op_id: str) -> dict[str, Param]:
    try:
        return {param.name: param for param in _operation(op_id).params}
    except KeyError:
        return {}


def param_label(op_id: str, name: str) -> str:
    """What the form of an operation calls one of its params; the name as it was given, in words, for one that
    no form here has."""
    held = _params_of(op_id).get(name)
    return name.replace('_', ' ') if held is None else held.label


def value_words(param: Param | None, value: Any) -> str:
    """A value of a step as its form shows it: a choice by its label, a number at display
    precision with its unit, SI for a quantity."""
    if value is None or value == '':
        return 'Blank'
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    if isinstance(value, (int, float)):
        from hertzforge.units import SI

        kind = None if param is None else 'length' if param.length else param.quantity
        unit = SI.label_text(kind) if kind else '' if param is None else param.unit or ''
        return f'{value:.4g} {unit}'.rstrip()
    if param is not None and param.type == 'enum':
        return next((each.label for each in param.options if each.value == value), str(value))
    if isinstance(value, str) and re.fullmatch(r'[-+\d.eE,;:\s]+', value):
        from hertzforge.core.ranges import digits

        # a list of numbers, a unit converted among them: 0.15 in is 0.0038099999999999996 m
        return re.sub(r'(?<![\w.])\d+\.\d+(?:[eE][-+]?\d+)?(?![\w.])',
                      lambda each: digits(float(each[0])), value)
    return str(value) if isinstance(value, str) else json.dumps(value)


def _choices(record: DerivationRecord, kind: str) -> list[list[str]]:
    """Every value of a record's steps and who chose it, a row each. The word is in capitals as
    the workspace shows it: an agent's choice a person approved is `APPROVED`. The param's own
    name, and `Value` as the param holds it, are for a form that is opened on what a step was run
    with; `Shown` is the value for a person. A damage-weighted sum of before its hold was a figure
    has a row for the 3 dB it was held at, so that a form opened on it holds it there too."""
    from hertzforge.core.reference_matrix import hold_recorded

    rows = []
    for k, step in enumerate(record.steps):
        params, now = _params_of(step['operation']), hold_recorded(step['params'])
        values = {**now, **step['params']}
        for name, chosen in {**step['chosen'], **{
                each: choice('default') for each in now if each not in step['params']}}.items():
            asked = params.get(name)
            if asked is not None and asked.unasked(kind, values[name]):
                continue
            approved = chosen.get('approved_by')
            value = values[name]
            rows.append([str(k + 1), param_label(step['operation'], name),
                         value if isinstance(value, str) else json.dumps(value),
                         'APPROVED' if approved else chosen['by'].upper(),
                         approved or ', inside '.join(filter(None, (
                             chosen.get('name') or (
                                 STATION if chosen['by'] == 'person' else None),
                             chosen.get('policy')))), name,
                         value_words(params.get(name), value)])
    return rows


def _done_again_by(project: Any, step: Mapping[str, Any]) -> tuple[str, str]:
    """(the operation whose form does a step again, why there is none in words). A step recorded by
    hand that says what to run is done again by the operation it names where that records itself,
    and by Add Step, which runs it, where it does not."""
    if not step.get('by_hand'):
        return step['operation'], ''
    why = cannot_run(project, step['operation'], step['params'])
    if why:
        return '', f'It was recorded by hand, and {why}'
    op = _named_operation(step['operation'])
    assert op is not None
    return (op.id if _records_itself(op.id) else _BY_HAND.op), ''


def _when(at: str) -> str:
    """A time of a record, "2026-12-24T12:02:33+00:00", as a person reads it."""
    return when_said(at)


def _history(record: DerivationRecord) -> list[list[str]]:
    """A row for each step, acceptance or line added to the sheet that stood in a record and does
    not any more."""
    rows = []
    for each in record.history:
        if not {'step', 'acceptance', 'line'} & set(each):
            continue                                    # a step put back, which stands again
        what = (each['acceptance']['finding'] if 'acceptance' in each
                else each['line']['text'] if 'line' in each
                else _op_title(each['step']['operation']))
        rows.append([str(each.get('number', '')), UNDONE[each['what']], what,
                     each['by'].get('name') or (STATION if each['by']['by'] == 'person' else ''),
                     _when(each['at'])])
    return rows


def _opens_with(project: Any, name: str, kind: str,
                now: Sequence[tuple[str, dict[str, Any], int]]) -> list[list[str]]:
    """What the form of each operation that reads several sources opens with ticked, a source to
    a line."""
    from .ops_specify_flow import _measured  # it reads this module

    rows = []
    record = project[name] if name else None
    made_at = ('combine', 'shape', 'margin_duration')
    if record is not None and kind in _DENSITY and any(
            step['stage'] in made_at and step['produced'] for step in record.steps):
        # the levels of what the derivation made, and not those of one record it was made of
        last = next((each['name'] for step in reversed(record.steps) for each in step['produced']
                     if step['stage'] in made_at
                     and record.aliases.get(each['name'], each['name']) in project), '')
        rows.append(['project.reference_from_levels', record.aliases.get(last, last)])
    for op_id in dict.fromkeys(op for stage in STAGES for op in offered_at(stage, kind)):
        held = _params_of(op_id)
        if 'more' in held and 'source' in held:
            kinds = held['source'].kinds
            # an event of tables or predictions alone has nothing measured to prefer to them
            rows.append([op_id, '\n'.join(
                _measured(project, name, kinds, op_id, now)
                or _measured(project, name, kinds, op_id, now, CLASSES))])
    return rows


def _files_changed(project: Any, sources: Sequence[Mapping[str, Any]]) -> list[list[str]]:
    """A row for each source of an event whose file, or the file of what it was made from, holds
    something else on the disk than it did when it was brought in."""
    from .projects import changed_on_disk  # it reads modules that read this one

    rows = []
    for name in dict.fromkeys(each['object'] for each in sources):
        entry = next((each for each in reversed(list(project.data_index)) if each.path and any(
            of == name or project._descends_from(name, of) for of in each.objects)), None)
        if name in project and entry is not None and changed_on_disk(entry):
            rows.append([name, entry.path, ('Import the file again from there, and say that it '
                                            'takes the place of what came from it')])
    return rows


@nothing_changes()
def stages(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.derivation_stages`: where a derivation stands, a row per stage, what waits for
    a person, what each source became at Screen and Reduce, what each step did, who chose
    each value, and what to know of a step (`step_facts`). Of a derivation, or of an event
    before one is started. Nothing is changed."""
    from .ops_specify_check import asks, to_issue, tolerance_rows, unchecked  # and so do these
    from .ops_specify_flow import opens_on  # it reads this module
    from .ops_specify_names import no_unit, of_event, same_table
    from .ops_specify_redo import accepting, listed_findings, not_done, to_run, undoes
    from .projects import accepted_as_read

    name = params['derivation']
    record: DerivationRecord | None = None
    if name:
        if params['environment'] or params['event']:
            raise bad_request('a derivation says which event it is of: give it alone, or an '
                              'environment and an event',
                              of_param('derivation', 'environment', 'event'))
        record = project[name]
        of, wanted = record.aliases.get(record.environment, record.environment), record.event
    elif params['environment'] and params['event']:
        of, wanted = params['environment'], params['event']
    else:
        raise bad_request('stages are read of a derivation, or of an environment and its event',
                          of_param('derivation', 'environment', 'event'))
    life = project.get(of)
    if not isinstance(life, Environment):
        life = None
    event = None if life is None else next(
        (each for each in life.events if each['name'] == wanted), None)
    if event is None and record is None:
        raise refused(f'{of} has no event {wanted!r}', detail=of_param('event'))
    if record is not None and record.frozen and record.event_held is not None:
        # an issued record is of the event as it was then
        event = record.event_held
    kind = 'random' if event is None else event['kind']

    found = open_findings(project, record, life, event)
    shown, held_as_one = together(found) if record is None else listed_findings(
        project, record, found)
    findings = [each for each in shown if each.severity == 'blocks']
    waiting = {stage: sum(1 for each in findings if each[0] == stage) for stage in STAGES}
    # a finding of several stages is listed once, and each of its stages waits
    held_up = {each.stage for each in held_as_one if each.severity == 'blocks'}
    if record is not None:
        held_up |= not_done(project, record, found)
    steps = [] if record is None else record.steps
    at = {stage: [step for step in steps if step['stage'] == stage] for stage in STAGES}
    sources = [] if event is None else event['sources']
    issued = record is not None and record.frozen
    since = since_issue(record, project) if issued else []
    files_changed = [] if issued else _files_changed(project, sources)
    # what a replication needs is said of each stage, since most of them are not for it
    needs = None if kind != 'replication' else _of_a_replication(
        project, event, record, at)
    rows = []
    for k, stage in enumerate(STAGES):
        begun = bool(at[stage]) or (stage == 'sources' and bool(sources))
        # with a derivation started, what is done at the sources is done
        later = any(at[each] for each in STAGES[k + 1:]) or (stage == 'sources' and record is not None)
        state = (NEEDS_A_PERSON if waiting[stage] or stage in held_up else
                 (INPUTS_CHANGED if since else DONE) if issued and (begun or stage == 'check_issue') else
                 NOT_STARTED if not begun else DONE if later else IN_WORK)
        said = [_said_of_steps(at[stage])] if at[stage] else []
        if needs is not None and not begun and stage != 'sources':
            if stage in needs:
                said += [needs[stage]] if needs[stage] else []
            elif state == NOT_STARTED:
                state = NOT_NEEDED
                said.append('Its records are screened already, or accepted as they are'
                            if stage == 'screen' else
                            'A replication does not need this stage. Its waveform is made with '
                            f'{_op_title("project.replication_reference")}, at '
                            f'{STAGE_LABELS["check_issue"]}')
        if stage == 'sources' and sources:
            said.insert(0, f'{count_of(len(sources), "source")}: '
                        + ', '.join(each['object'] for each in sources))
        if stage == 'sources' and files_changed:
            said.append('The file of ' + ', '.join(row[0] for row in files_changed)
                        + ' has changed on disk')
        if stage == 'check_issue' and issued:
            said.append(f'Issued as revision {record.revision} by {record.issued["by"]}')
            said += [*since_said(since), *origin_since(record, project)]
        if stage == 'check_issue' and record is not None and (
                any(each.kind == 'no_check' for each in found) or issued and unchecked(record)):
            said.insert(0, 'Not checked')
        rows.append([STAGE_LABELS[stage], state, '; '.join(said),
                     ', '.join(offered_at(stage, kind)), str(waiting[stage] or ''),
                     opens_on(project, name, kind, stage, [each[:4] for each in findings])])
    views = [v.table('Stages', ('Stage', 'State', 'Summary', 'Operations', 'Waiting', 'Opens on'),
                     rows),
             v.table('Waiting for a person',
                     ('Stage', 'Finding', 'Default action', 'Can be accepted', 'Id',
                      'Why it cannot be accepted', 'Shown'),
                     [[STAGE_LABELS[each.stage], each.finding, each.clearing,
                       'Yes' if accepts else 'No', each.id, why_not, each.words]
                      for each in findings for accepts, why_not in [
                          (each.accepts, each.why_not) if record is None else
                          accepting(project, record, found, each)]])]
    if record is not None:
        now = became(project, name)
        views += [v.table(f'{name}, {record.describe()}',
                          ('Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note',
                           'Recorded by hand', 'Again', 'Not again'),
                          [[str(k + 1), STAGE_LABELS[step['stage']],
                            _op_title(step['operation']), step['operation'],
                            ', '.join(entry['name'] for entry in step['reads']),
                            ', '.join(entry['name'] for entry in step['produced']),
                            _noted(step), 'Yes' if step.get('by_hand') else '',
                            *_done_again_by(project, step)] for k, step in enumerate(steps)]),
                  v.table('Who chose each value',
                          ('Step', 'Parameter', 'Value', 'Chosen by', 'Name', 'Param', 'Shown'),
                          _choices(record, kind)),
                  # by its place, since the name it is accepted by is kept in SI
                  v.table('What is accepted', ('Acceptance', 'As it is read'),
                          [[str(k), said] for k, said in enumerate(accepted_as_read(record))]),
                  v.table('What each source became', ('Object', 'Of', 'Class', 'Step'),
                          [[made, source['object'], source['class'], str(step or '')]
                           for made, source, step in now]),
                  v.table('Sources each operation opens with', ('Operation', 'Sources'),
                          _opens_with(project, name, kind, now)),
                  v.table('What bringing it up to date runs', ('Step', 'Operation', 'Not by itself'),
                          to_run(project, record, found)),
                  v.table('What issuing asks', ('Param', 'Opens with', 'Said'), asks(
                      project, record, life, sum(1 for each in found if each.severity == 'look'))),
                  v.table('Source files that changed on disk', ('Source', 'File', 'What to do'),
                          files_changed),
                  v.table('What will be issued',
                          ('Specification', 'Name', 'Revision', 'Overall level', 'Duration',
                           'Against'),
                          to_issue(project, record, life)),
                  v.table('What is no longer in it',
                          ('Was step', 'What became of it', 'What', 'By', 'At'),
                          _history(record)),
                  v.table('What to know of a step', ('Step', 'Record', 'Fact', 'Shown'),
                          [[str(each['step']), each['record'], CALLED[each['fact']], each['said']]
                           for each in facts_of(steps)])]
    # after the others, which readers take by their place
    if record is not None and not issued and (reads := [
            [str(k + 1), was, now] for k, rests in enumerate(what_stands(project, record))
            for was, now in dict.fromkeys((each.name, each.now[0]) for each in rests
                                          if each.now is not None and each.now[0] != each.name)]):
        views.append(v.table('What a step reads now', ('Step', 'It read', 'Now'), reads))
    if not issued:
        views.append(v.table('Objects that state no unit', ('Object',),
                             [[each] for each in project if no_unit(project[each])]))
        if life is not None and event is not None:
            views += same_table(of_event(project, of, event['name']))
    if record is not None and (kept := kept_values.rows(project, name, issued=bool(issued))):
        views.append(v.table(kept_values.TITLE, kept_values.COLUMNS, kept))
    if record is not None and not issued and (bands := tolerance_rows(project, record)):
        views.append(v.table('Tolerance of what would be issued', (
            'Specification', 'Band', 'About the level', 'Chosen by'), bands))
    if record is not None and (undo := undoes(project, name)) is not None:
        views.append(v.table('Undo', ('Undo takes back', 'Steps'),
                             [[undo['label'], str(undo['steps'])]]))
    return views


OPERATIONS = all_whole((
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
        summary='Change an event of a service life. A blank text, "Unchanged" or -1 leaves '
                'that part as it is.',
        params=(ENVIRONMENT, EVENT, Param('new_name', 'New name', 'string', default=''),
                Param('kind', 'Kind', 'enum', default='',
                      options=(Option('', 'Unchanged'), *KIND_OPTIONS)),
                Param('duration_s', 'Duration, each time (-1: unchanged)', 'number', unit='s',
                      default=float(UNCHANGED), min=float(UNCHANGED)),
                Param('occurrences', 'Occurrences (-1: unchanged)', 'integer', default=UNCHANGED,
                      min=UNCHANGED, step=1),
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
                'and its content hash are read from it. Origin states that for one that does '
                'not say, as an object read from most files does not. The weight and the '
                'uncertainty adder are for a combination that reads them. The unit is which '
                'article or vehicle it was measured on: records of one unit are not independent, '
                'and a reference matrix says so where every record names its unit. Several '
                'objects can be named at once: each is a source of its own, and all have the '
                'class, the origin and the rest given. Where one is refused, none is added.',
        params=(ENVIRONMENT, SOURCE, MORE_SOURCES, EVENT,
                Param('source_class', 'Class', 'enum',
                      options=tuple(Option(each, each.capitalize()) for each in CLASSES)),
                Param('weight', 'Weight', 'number', default=1.0, min=0.0, step=0.1),
                Param('uncertainty_db', 'Uncertainty adder', 'number', default=0.0, unit='dB',
                      min=0.0, step=0.5),
                Param('unit', 'Unit it was measured on, an article or vehicle (blank: not known)',
                      'string', default=''),
                ORIGIN,
                Param('data_unit', 'Unit of its values', 'string', default='',
                      required_when='the source states no unit',
                      reads='a unit, such as g or g^2/Hz; "not stated" if nobody knows it')),
        outputs=('table',), run=add_source, edits=True),
    Operation(
        id='project.set_source_origin', title='Set Origin', workspace='specify',
        summary='State whether a source of an event was measured or simulated, where the source '
                'does not say it itself. The event keeps who stated it, and no step is to be done '
                'again for it.',
        params=(ENVIRONMENT, EVENT, Param('name', 'Source', 'string'),
                replace(ORIGIN, required_when='the source does not say it itself')),
        outputs=('table',), run=set_origin, edits=True),
    Operation(
        id='project.remove_environment_source', title='Remove Source', workspace='specify',
        summary='Take a source out of an event. The object stays in the project.',
        params=(ENVIRONMENT, EVENT, Param('name', 'Source', 'string')),
        outputs=('table',), run=remove_source, edits=True),
    Operation(
        id='project.answer_changed_source', title='Changed Source', workspace='specify',
        summary='Say what is right of a source that changed since it was added: use it as it is '
                'now, and do again the steps that used the other, or keep what was recorded. To bring '
                'in a file that was sent again, import it, delete the old object in the project '
                'tree and give the new one its name.',
        params=(DERIVATION, Param('source', 'Source', 'string'),
                Param('use', 'Which is right', 'enum', options=tuple(
                    Option(use, label) for use, label in CHANGED_SOURCE.items())),
                Param('by', 'Chosen by', 'string'),
                Param('text', 'In your words', 'string', default='')),
        outputs=('reading', 'table'), run=answer_changed_source, edits=True),
    Operation(
        id='project.plan_specifications', title='What It Issues', workspace='specify',
        summary='What a service life will issue, an event at a time, and every revision it '
                'has issued.',
        params=(ENVIRONMENT,), outputs=('table',), run=plan),
    Operation(
        id='project.start_derivation', title='Start Derivation', workspace='specify',
        summary='Start the record of how a specification is derived for an event, or the '
                'next revision of one issued from it, with every step of it kept but those left '
                'out. One that was changed after it was issued is revised only by a person who '
                'is named, and the new record says so.',
        params=(ENVIRONMENT, EVENT, Param('name', 'Name', 'string', default=''),
                Param('revises', 'Next revision of', 'enum', default='',
                      options_from='objects:derivation_record'),
                Param('steps_kept', 'Steps kept', 'string', default='all',
                      reads='steps by number, "1-4, 6"; "all" or "none"',
                      shown_when_given='revises'),
                Param('by', 'Started by', 'string', default='', shown_when_given='revises')),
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
                'name to a line. Run it now runs the operation named and records what it makes.',
        params=(DERIVATION,
                Param('stage', 'Stage', 'enum', options=tuple(
                    Option(stage, STAGE_LABELS[stage]) for stage in STAGES)),
                Param('operation', 'Operation', 'string'),
                Param('params', 'Parameters (JSON)', 'string', default='{}',
                      structured='json_object'),
                Param('chosen', 'Who chose each (JSON)', 'string', default='{}',
                      structured='json_object'),
                Param('reads', 'Read', 'string', default='', multiline=True),
                Param('produced', 'Made', 'string', default='', multiline=True),
                Param('note', 'Note', 'string', default=''),
                Param('run', 'Run it now', 'boolean', default=False)),
        outputs=('table',), run=append_step, edits=True),
    Operation(
        id='project.accept_derivation_finding', title='Accept a Finding', workspace='specify',
        summary='Record in a derivation that a named person accepts a finding or a condition, '
                'by its name and in their own words. Several are each recorded, with the one name '
                'and reason. The finding stands, and no longer holds the issue; the report '
                'prints it with their name.',
        params=(DERIVATION, Param('finding', 'Finding or condition, one to a line', 'string',
                                  multiline=True),
                Param('by', 'Accepted by', 'string'),
                Param('text', 'In your words', 'string', default='')),
        outputs=('table',), run=accept, edits=True),
    Operation(
        id='project.confirm_brought_in', title='Confirm Import', workspace='specify',
        summary='Confirm what an object an agent imported says a person did: a signature, an '
                'acceptance, an approval, an issued revision or the checks of a model. It holds '
                'nothing until then. Who confirms, when and the hash of the content are kept.',
        params=(Param('object', 'Object', 'enum', options_from='objects:' + '|'.join(BROUGHT)),
                Param('by', 'Confirmed by', 'string'),
                Param('whole_file', 'Confirm all that this agent brought in from the same file',
                      'boolean', default=False)),
        outputs=('reading',), run=confirm_brought_in, edits=True),
    Operation(
        id='project.issue_derivation', title='Issue Revision', workspace='specify',
        summary='Freeze a derivation as the next revision and list its specification under '
                'the service life. The specification is the one the derivation ends in unless '
                'one is named, and one that others were made after is issued only by choice. '
                'What an agent chose, here or in a derivation this one rests on, is approved by the '
                'person who issues it, and recorded where it was chosen.',
        params=(DERIVATION, SPECIFICATION,
                Param('name', 'Name, before its revision (blank: the specification\'s own)', 'string', default=''),
                Param('revises', 'Revises, an issued specification of the event', 'string',
                      default=''),
                Param('with_open', 'Issue with the findings to look at still open', 'boolean',
                      default=False),
                Param('unchanged', 'Issue it though nothing was changed', 'boolean',
                      default=False),
                Param('by', 'Issued by', 'string'),
                Param('earlier', 'Issue an earlier specification by choice', 'boolean',
                      default=False),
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
        outputs=('reading', 'table'), run=replay_record,
        cheaper=(('Every step runs again, so a long record or a large matrix takes as long as it '
                 'took to derive. Open Findings runs nothing again and says at once whether the '
                 'sources and the results are still what was recorded.'), {})),
))
