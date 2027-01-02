"""Run All Stages: a derivation taken on by the rules alone, with no model behind them.

Each stage's operation is run as its form opens in the Specify workspace: on the measured sources
as the last step left them, or on what the last step made, with every value its own Suggest gives
and every other at its default. A step says so: its values are chosen by `default`, and its note
has the reason of each value suggested.

What a person answered in an earlier step of the same operation is taken again, as that person's
(`sine_answers`): a swept sine is taken past its limit so, with the sweep a record holds, a margin,
a notch and a sweep rate that were stated before.

It stops at a finding that blocks an issue and that no stage still to run clears, at what no rule
chooses (a class the evidence does not give, one limit or a matrix, a tolerance, a margin), and
ahead of Check and Issue, whose accepting, signing and issuing are a person's. It accepts nothing
and issues nothing."""

from __future__ import annotations

import copy
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hertzforge.core.derivation import DerivationRecord, OpenFinding, open_findings
from hertzforge.core.environment import ROUTE_MARKS, Environment, how_mapped
from hertzforge.core.progress import Cancelled
from hertzforge.core.ranges import hertz
from hertzforge.core.wording import count_of, joined, unmarked

from . import ops_environment as env
from . import projects
from . import views as v
from .by_rules import by_rules
from .descriptors import REQUIRED, Operation, Param, Resolved
from .op_progress import hook
from .ops_specify_mission import IN_THE_DAMAGE
from .protocol import ProtocolError, refused
from .redo import _current
from .sine_answers import LIMIT_OP, MARGIN_OP, NOTCH_OP, SHAPE_OP, SWEEP_OP, TRACK_OP, told
from .specify_status import _suggest
from .stale_together import KIND
from .whole_steps import all_whole

RUN_ALL = 'project.run_all_stages'
SCREEN, REDUCE = 'project.screen_data', 'project.reduce_data'
COMBINE, SHAPE = 'project.combine_sources', 'project.shape_profile'
FIND, LIFT, MIXED = 'project.find_tones', 'project.lift_tones', 'project.mixed_specification'
SCREEN_SHOCKS, LIMIT_SHOCKS = 'project.screen_shocks', 'project.limit_shocks'
REPLICATE = 'project.replication_reference'
CLASSES = 'project.suggest_tone_classes'

#: the operations of each kind of event the rules can run, in order, each at its stage
SEQUENCES: dict[str, tuple[tuple[str, str], ...]] = {
    'random': (('screen', SCREEN), ('reduce', REDUCE), ('combine', COMBINE), ('shape', SHAPE)),
    'random_and_tones': (('screen', SCREEN), ('reduce', FIND), ('combine', LIFT),
                         ('combine', COMBINE), ('shape', SHAPE), ('shape', MIXED)),
    'shock': (('screen', SCREEN_SHOCKS), ('reduce', 'project.reduce_shocks'),
              ('combine', LIMIT_SHOCKS)),
    'sine': (('screen', SCREEN), ('reduce', TRACK_OP), ('combine', LIMIT_OP), ('shape', SHAPE_OP),
             ('margin_duration', MARGIN_OP), ('margin_duration', NOTCH_OP),
             ('margin_duration', SWEEP_OP)),
    'replication': (('screen', SCREEN), ('check_issue', REPLICATE)),
}
#: the last stage done by a step of another operation, where it is not the stage it is recorded at
REACHES = {
    **dict.fromkeys(('project.derive_specification', 'project.field_limit',
                     'project.create_specification', 'project.derive_limit_rebuild',
                     'project.reference_from_levels'), 'shape'),
    **dict.fromkeys(('project.derive_reference_matrix', 'project.derive_table_reference'),
                    'margin_duration'),
    # a conditioned record is a new one, and is screened as one
    'project.condition_shocks': 'sources',
    # played as it was measured: nothing is shaped or raised
    'project.replicate_shock': 'margin_duration'}
#: the operations that ask for what no rule chooses, by the kind of event and the stage, in order
PERSONS: dict[tuple[str, str], tuple[str, ...]] = {
    ('random', 'margin_duration'): ('project.add_margin',),
    ('random_and_tones', 'margin_duration'): ('project.margin_on_tones',
                                              'project.scale_specification'),
    ('shock', 'shape'): ('project.shape_shock',),
    ('shock', 'margin_duration'): ('project.margin_shock',),
}
#: the ceilings on a component's own response: a specification by its kind, and never the level of the test
CEILINGS = 'project.response_limits'
#: steps that make something to read beside the derivation, and take it no further; and the allowance
#: for a map's error, which is no margin and leaves a profile a profile
BESIDE = frozenset({'project.life_damage', 'project.add_expansion_allowance', CEILINGS})
APPLY = 'project.apply_finding_action'
#: how the finding of an agent's values begins: a person approves them on issuing
APPROVAL = 'An agent chose'
MEASURED = ('field', 'lab')
#: the operations that read the shocks marked on several records
READS_MARKS = ('project.screen_shocks', 'project.reduce_shocks', 'project.limit_shocks')


@dataclass(frozen=True)
class Halt:
    """Where it stops: the stage, why, what a person supplies, and the findings in the way when
    some are, the first by name, with whether a screen offers to accept each and why not."""

    stage: str
    why: str
    supply: str
    finding: str = ''
    found: tuple[OpenFinding, ...] = ()
    accepts: Sequence[tuple[bool, str]] = ()


@dataclass
class Form:
    """An operation's form as the rules fill it in: the values it does not leave at their default,
    why each suggested one is what it is, and who chose those kept from a step before."""

    values: dict[str, Any]
    reasons: list[str] = field(default_factory=list)
    chosen: dict[str, Any] = field(default_factory=dict)


class _Asks(Exception):
    """A choice no rule makes: why, and what a person supplies."""

    def __init__(self, why: str, supply: str) -> None:
        super().__init__(why)
        self.why, self.supply = why, supply


# ---- where it is ----------------------------------------------------------------------------


def _event(project: Any, name: str) -> tuple[Any, dict[str, Any] | None]:
    record = project[name]
    life = project.get(record.aliases.get(record.environment, record.environment))
    if not isinstance(life, Environment):
        return None, None
    return life, next((each for each in life.events if each['name'] == record.event), None)


def _reads(source: Mapping[str, Any], classes: Collection[str] = MEASURED) -> bool:
    """Whether a form that reads sources of these classes opens on this one. A field record taken to
    a component is a model's prediction by its class, and is what its event has."""
    return source['class'] in classes or classes is MEASURED and 'mapped' in source


def _measured(project: Any, name: str, kinds: Sequence[str], op_id: str = '',
              held: Sequence[tuple[str, dict[str, Any], int]] | None = None,
              classes: Collection[str] = MEASURED) -> list[str]:
    """The objects a form that reads sources opens on: what was measured, of a kind the operation
    takes, each as the last step that worked on it left it, and one for each channel of a source:
    its spectra, and its matrix of cross spectra only for an operation that reads one. `held` is
    what `became` says, where it was asked already, and `classes` those of source it is of."""
    from .same_record import MATRICES, channels

    # a record whose shocks were all unmarked has none to read
    marked = op_id in READS_MARKS
    of: dict[str, list[tuple[str, int]]] = {}
    for made, source, step in env.became(project, name) if held is None else held:
        if _reads(source, classes) and made in project \
                and projects.kind_of(project[made]) in kinds \
                and not (marked and projects.kind_of(project[made]) == 'time_history'
                         and not project[made].shocks and _was_marked(project, name, made)):
            of.setdefault(source['object'], []).append((made, step))
    if op_id == SCREEN:
        # what was recorded: its screened copy has been screened
        return [each for each in of if each in project
                and projects.kind_of(project[each]) in kinds]
    out: list[str] = []
    for made in of.values():
        wanted = [each for each in made
                  if _is_matrix(project[each[0]]) == (op_id in MATRICES)] or made
        latest = [each for each, step in wanted if step == max(step for _each, step in wanted)]
        read: list[set[str]] = []
        for each in latest:
            dofs = channels(project, each)
            if not any(dofs & before or not dofs for before in read):
                out.append(each)
                read.append(dofs)
    return out


def _was_marked(project: Any, name: str, record: str) -> bool:
    """Whether the last step of a derivation that marked this record by hand left it no shock."""
    from .marked_sources import marks_of

    return any(held['record'] == record for step in project[name].steps
               if (held := marks_of(step)) is not None)


def _is_matrix(obj: Any) -> bool:
    """Whether an object holds cross terms between its channels."""
    return any(other and other != dof for dof, other in zip(
        getattr(obj, 'response_dof', None) or (), getattr(obj, 'reference_dof', None) or (),
        strict=False))


def _left(project: Any, name: str, kind: str) -> list[tuple[str, str]]:
    """The operations still to run: those after the last step that took the derivation on."""
    sequence = list(SEQUENCES[kind])
    if kind in IN_THE_DAMAGE and not _measured(project, name, ('time_history',)) \
            and _measured(project, name, ('psd',)):
        # spectra come reduced; there are no samples to screen
        sequence = [each for each in sequence if each[1] not in (SCREEN, REDUCE)]
    if kind == 'sine' and not _measured(project, name, ('time_history',)) \
            and _measured(project, name, ('sine_level', 'sine_level_set')):
        # levels come tracked; there is no sweep to screen or to read
        sequence = [each for each in sequence if each[1] not in (SCREEN, TRACK_OP)]
    ids, order = [op for _stage, op in sequence], list(env.STAGE_LABELS)
    if kind == 'sine':
        # a step before it was done again: every stage from there on is told what it was told
        steps = project[name].steps
        old = [ids.index(step['operation']) for k, step in enumerate(steps)
               if step['operation'] in ids and not step.get('by_hand') and not _current(steps, k)]
        if old:
            return sequence[min(old):]
    for step in reversed(project[name].steps):
        op = step['operation']
        if op in ids and not step.get('by_hand'):
            return sequence[ids.index(op) + 1:]
        if op in BESIDE or not (step['produced'] or op == APPLY):
            continue
        reached = order.index(REACHES.get(op, step['stage']))
        return [each for each in sequence if order.index(each[0]) > reached]
    return sequence


def _to_run(project: Any, name: str, kind: str) -> list[tuple[str, str]]:
    """What is left, without what a person passed over: a notch nobody made, and a margin a
    sweep was set without."""
    left = _left(project, name, kind)
    if kind != 'sine':
        return left
    passed = {op for op in (MARGIN_OP, NOTCH_OP) if told(project, name, op) is None and (
        op == NOTCH_OP or told(project, name, SWEEP_OP) is not None)}
    return [each for each in left if each[1] not in passed]


#: what a person supplies where no earlier step says it: why, and what
ASKED = {
    TRACK_OP: ('no step says what sweep the records hold, and they do not say it',
               'The ends of the sweep, its rate and its way, in Track Sine Sweep.'),
    MARGIN_OP: ('no rule chooses a margin', ('The margin and the reason for it, in Add Sine '
                                             'Margin. With none, go on to Set Sweep.')),
    SWEEP_OP: ('no rule chooses a sweep rate',
               ('The rate, the number of sweeps and the tolerances, in Set Sweep. Notch first, in '
                'Notch Sine Profile, where a response has to be held.')),
}


def _answered(project: Any, name: str, op: Operation) -> None:
    """Ask a person for what an operation needs and no earlier step of the derivation says."""
    if op.id in ASKED and told(project, name, op.id) is None:
        raise _Asks(*ASKED[op.id])
    if op.id == NOTCH_OP:
        made = sum(step['operation'] == NOTCH_OP and not step.get('by_hand')
                   for step in project[name].steps)
        if made > 1:
            raise _Asks(f'{made} notches were made, one on the other',
                        'Each notch again, in Notch Sine Profile, on the profile as it is now.')


def _past_margin(project: Any, name: str) -> bool:
    """Whether the last step that made something has the margin on it."""
    order = list(env.STAGE_LABELS)
    for step in reversed(project[name].steps):
        if step['produced'] and step['operation'] not in BESIDE:
            reached = REACHES.get(step['operation'], step['stage'])
            return order.index(reached) >= order.index('margin_duration')
    return False


def _blocked(project: Any, name: str, left: Sequence[tuple[str, str]]) -> Halt | None:
    """The findings that block an issue and are a person's to answer before the next stage; not
    one of a step that is about to be done again, nor one that a stage still to run clears, nor
    the approval of what an agent chose, which is given on issuing, nor that no check was made,
    which is of what is issued (`_end` says it)."""
    from .ops_specify_redo import accepting, listed_findings  # it reads this module

    record, again = project[name], {op for _stage, op in left}
    to_come = {stage for stage, _op in left}

    def stops(each: OpenFinding) -> bool:
        return (each.severity == 'blocks' and not each.finding.startswith(APPROVAL)
                and each.kind not in ('no_check', 'check_time')
                and each.cleared_at not in to_come
                and not any(record.steps[k]['operation'] in again for k in each.steps))

    # told as Open Findings tells them: the stale steps as one, and what settles that
    every = open_findings(project, record, *_event(project, name))
    shown, held = listed_findings(project, record, every)
    found = tuple(each for each in shown if (any(map(stops, held)) if each.kind == KIND
                                             else stops(each)))
    if not found:
        return None
    first, more = found[0], len(found) - 1
    return Halt(first.stage, ('a finding blocks the issue' if not more else
                              f'{count_of(len(found), "finding", verb="block")} the issue, the '
                              f'one named and {more} '
                              f'more') + f'. {first.effect}'.rstrip(),
                f'{first.clearing.rstrip(".")}.'
                + (f' Then the {more} more, each in Open Findings; run it again when none is left.'
                   if more else ' Then run it again.'), first.finding, found,
                [accepting(project, record, every, each) for each in found])


def _end(project: Any, name: str, kind: str) -> Halt:
    """Where the rules end with nothing in the way."""
    if kind == 'replication' or _past_margin(project, name):
        return Halt('check_issue', 'what is left is a person\'s: accepting, signing and issuing',
                    'Settle what is open, check it against the station, and issue it.')
    if kind == 'shock':
        if any(step['stage'] == 'shape' and step['produced'] for step in project[name].steps):
            return Halt('margin_duration', 'no rule chooses a margin',
                        'The margin and the reason for it, in Add Shock Margin.')
        return Halt('shape', 'no rule chooses the tolerance a shock is held to',
                    'The tolerance the test is held to, in Shape Shock.')
    supply = 'The margin and the reason for it, in Add Margin.' if kind == 'random' else \
        'The margin and the reason for it, in Margin on Tones for the tones and in Scale ' \
        'Specification for the floor.'
    classed = next((step for step in reversed(project[name].steps) if step['operation'] == LIFT),
                   None)
    if classed is not None and classed['chosen'].get('classes', {}).get('by') != 'person':
        supply += ' The rules decided the class of every tone, by the evidence in Find Tones: look at '\
                  'each.'
        if apart := [each['frequency_hz'] for each in (classed['quality'] or [{}])[0].get('candidates', ())
                     if each.get('tests_disagree')]:
            supply += f' The tests disagree on {", ".join(map(hertz, apart))}.'
    life, _held = _event(project, name)
    several = 0 if life is None else sum(each['kind'] in IN_THE_DAMAGE for each in life.events)
    if several > 1:
        supply += (f' The life has {several} random events: Suggest Test Track says whether one '
                   'test of equal damage fits them, given the time the test can run.')
    return Halt('margin_duration', 'no rule chooses a margin', supply)


def opens_on(project: Any, name: str, kind: str, stage: str,
             found: Sequence[tuple[str, str, str, bool]] = ()) -> str:
    """The operation a stage opens on: the one the rules would run next there, or the one that asks
    for what no rule chooses. '' where neither names one, and at Sources, which opens on what the
    event lacks. `name` is '' before a derivation is started, and `found` is what waits for a
    person (`core.derivation.findings`)."""
    record = project[name] if name else None
    if stage == 'check_issue' and record is not None and record.frozen:
        return 'project.plan_specifications'
    left = SEQUENCES[kind] if record is None else _left(project, name, kind)
    here = [op for at, op in left if at == stage]
    run = [op for at, op in SEQUENCES[kind] if at == stage]
    if here or (run and stage != 'check_issue'):
        # what the rules did there is what is done again
        then = here[0] if here else run[-1]
        # a limit alone is no floor to add tones to: it is shaped first
        return SHAPE if then == MIXED and not _floor_made(project, record) else then
    if asked := PERSONS.get((kind, stage)):
        done = {step['operation'] for step in (() if record is None else record.steps)}
        return next((op for op in asked if op not in done), asked[-1])
    if stage != 'check_issue':
        return ''
    blocked = any(not said.startswith(APPROVAL) for _stage, said, _action, _accepts in found)
    made = record is not None and any(step['produced'] for step in record.steps)
    return 'project.issue_derivation' if made and not blocked else 'project.check_feasibility'


def _floor_made(project: Any, record: Any) -> bool:
    """Whether a step made a specification, which tones can be added to."""
    return record is None or any(
        type(project.get(record.aliases.get(each['name'], each['name']))).__name__
        == 'Specification' for step in record.steps for each in step['produced'])


# ---- the forms ------------------------------------------------------------------------------


def _one_way(project: Any, names: Sequence[str], op: Operation) -> None:
    """Ask a person where these sources can be taken more than one way."""
    if op.id == REPLICATE and len(names) > 1:
        raise _Asks(f'{count_of(len(names), "record")} could be replicated, and a test follows one',
                    f'Pick which record to replicate: {", ".join(names)}.')
    if op.id == COMBINE:
        several = [each for each in names if len(set(project[each].response_dof)) > 1]
        if several and how_mapped(project[several[0]]).startswith(ROUTE_MARKS):
            raise _Asks(f'{several[0]} is a component\'s motion in several directions, and no rule '
                        'chooses between one shaker and several',
                        'For one shaker, a test along each axis: Derive Single-Axis Specifications makes '
                        'an event for each, or Take One Axis takes one here, and Run All Stages goes '
                        'on from there. For several, a matrix, in Derive Reference Matrix, which '
                        'takes a fatigue exponent, the service time, the test time and a margin.')
        if several:
            raise _Asks(f'{several[0]} has several channels, and they do not say how many '
                        'shakers the test has',
                        'For one shaker, the record of one channel in Combine Sources, read from '
                        'every source, or its channels pooled there into one limit. For '
                        'several, a matrix, in Derive Reference Matrix, which takes a fatigue '
                        'exponent, the service time, the test time and a margin.')


def _sources(project: Any, name: str, op: Operation) -> dict[str, str]:
    source = next(param for param in op.params if param.name == 'source')
    names = _measured(project, name, source.kinds, op.id)
    if not names:
        raise _Asks(f'the event has no measured source that {op.title} reads',
                    'Add a measured source to the event, or name the sources to read in the '
                    f'form of {op.title}.')
    _one_way(project, names, op)
    if op.id == REPLICATE:
        return {'source': names[0]}
    return {'source': names[0], 'more': '\n'.join(names[1:])}


def _made(project: Any, name: str, param: Param, op_id: str = '') -> str:
    """The last object the derivation made of a kind the param takes. The stages of a sine all make
    one kind, so there it is what the nearest stage before this one made last."""
    steps, sines = list(project[name].steps), [op for _stage, op in SEQUENCES['sine']]
    if op_id in sines:
        before = sines[:sines.index(op_id)]
        steps.sort(key=lambda step: before.index(step['operation'])
                   if step['operation'] in before else -1)
    for step in reversed(steps):
        if step['operation'] == CEILINGS \
                or op_id in sines and step['operation'] in sines[sines.index(op_id):]:
            continue
        for entry in reversed(step['produced']):
            if entry['name'] in project and projects.takes(project, param, entry['name']):
                return entry['name']
    raise _Asks(f'the derivation made nothing to take as {param.label.lower()}',
                f'Pick the {param.label.lower()} in the form.')


def _tones(project: Any, name: str) -> dict[str, str]:
    """The sines and the narrow bands the last Lift Tones took off the floors."""
    step = next((each for each in reversed(project[name].steps) if each['operation'] == LIFT), None)
    of = {projects.kind_of(project[entry['name']]): entry['name']
          for entry in (() if step is None else step['produced']) if entry['name'] in project}
    return {key: of[kind] for key, kind in (('tones', 'sine_sweep_specification'),
                                            ('narrowbands', 'specification')) if kind in of}


def _shock_settings(project: Any, name: str, op: Operation, form: Form) -> None:
    """What the last Screen Shocks read the events with, so every stage reads the same; before
    one, the grid Suggest Shock Settings gives. The band it gives is what 0 reads."""
    from .ops_specify_shock import READ

    asked = {param.name for param in READ} - {'source', 'more'}
    for k, step in reversed(list(enumerate(project[name].steps, 1))):
        if step['operation'] == SCREEN_SHOCKS and not step.get('by_hand'):
            for param in op.params:
                if param.name in asked and param.name in step['params']:
                    form.values[param.name] = step['params'][param.name]
                    form.chosen[param.name] = step['chosen'][param.name]
            form.reasons.append(f'The events are read as in step {k}.')
            return
    reading = env._operation('project.suggest_shock_settings')
    held = _resolved(project, reading, {key: form.values[key] for key in ('source', 'more')})
    rows = reading.run(project, held)[0]['rows']
    grid, why = next((value, why) for setting, value, why in rows if setting == 'Frequency grid')
    form.values['per_octave'] = grid.removeprefix('1/').removesuffix(' octave')
    form.reasons.append(f'Suggested frequency grid, {grid}: {why}.')


def _resolved(project: Any, op: Operation, values: Mapping[str, Any]) -> Resolved:
    """The params ready to run, none of them said to be sent: who asked for this chose none."""
    return Resolved(op.resolve(
        values, objects={each: projects.kind_of(obj) for each, obj in project.items()},
        verbs=projects.verbs_for(op, project)))


def _every_tone(classes: str) -> None:
    """Ask a person where the rules leave a tone without a class: they adopt the classes of all
    the tones or of none."""
    from .ops_specify_tones import undecided_tones

    left = undecided_tones(classes)
    if left:
        raise _Asks(f'the rules do not decide what the tone at {", ".join(left)} is, and they '
                    'take the classes of every tone or of none',
                    f'The class of the tone at {", ".join(left)}, in Find Tones. Its Suggest '
                    'shows the evidence and fills in the others.')


def _form(project: Any, name: str, op: Operation) -> Form:
    """The form of an operation as it opens at its stage, with what its Suggest fills in."""
    form = Form({'derivation': name})
    _answered(project, name, op)
    if op.id not in (MARGIN_OP, NOTCH_OP, SWEEP_OP) \
            and any(param.name == 'source' for param in op.params):
        form.values.update(_sources(project, name, op))
    for param in op.params:
        if (param.kinds or param.verb) and param.default is REQUIRED \
                and param.name not in form.values:
            form.values[param.name] = _made(project, name, param, op.id)
    if op.id == MIXED:
        form.values.update(_tones(project, name))
    if op.commits:
        form.values[op.commits] = True
    if op.id in [each for _at, each in SEQUENCES['shock']]:
        _shock_settings(project, name, op, form)
    for param in op.params:
        if param.suggest is None:
            continue
        shown = {each.name: each.default for each in op.params
                 if each.default is not REQUIRED} | form.values
        if param.shown_with and shown[param.shown_with[0]] not in param.shown_with[1:]:
            continue
        # of the form as it opens: a value nobody typed in the field is not compared with
        said = _suggest(project, param.suggest, {
            key: value for key, value in shown.items()
            if key != param.name or key in form.values})
        if param.suggest == CLASSES:
            _every_tone(said['value'])
        form.values[param.name] = said['value']
        value = 'blank' if said['value'] == '' else said['value'] if isinstance(
            said['value'], str) else f'{said["value"]:g} {param.unit or ""}'.rstrip()
        label = param.called
        form.reasons.append(f'Suggested {label[:1].lower()}{label[1:]}, {value}: '
                            f'{str(said.get("reason", "")).rstrip(".")}.')
    return form


def _stage(op_id: str) -> str:
    return next(stage for sequence in SEQUENCES.values() for stage, op in sequence if op == op_id)


# ---- the run --------------------------------------------------------------------------------


def _run(project: Any, name: str, op: Operation) -> list[str]:
    """One stage's operation, run and recorded: the row of it."""
    form = _form(project, name, op)
    before = len(project[name].steps)
    why = joined(('Run by Run All Stages.', *form.reasons))
    with by_rules(why, form.chosen):
        op.run(project, _resolved(project, op, form.values))
    step = project[name].steps[-1] if len(project[name].steps) > before else {'produced': ()}
    return [env.STAGE_LABELS[_stage(op.id)], op.title, op.id,
            ', '.join(entry['name'] for entry in step['produced']), joined(form.reasons)]


def _foreseen(project: Any, name: str, op: Operation, left: Sequence[tuple[str, str]]
              ) -> Halt | None:
    """What screening will find that stops the run. A check of the records is all a screen is, so
    it is run on a copy of the project that is then let go: the record and the life in it are
    copies, and the objects a screen only reads are not. What a later stage finds is of what the
    stages before it make, and is known when it is reached."""
    scratch = type(project)(
        project.name, dict(project), project.active_geometry, project.project_type,
        project.object_groups, copy.deepcopy(project.provenance), made_from=project.made_from,
        details=project.details, tests=project._tests)
    for each, obj in project.items():
        if isinstance(obj, (Environment, DerivationRecord)):
            dict.__setitem__(scratch, each, copy.deepcopy(obj))
    _run(scratch, name, op)
    return _blocked(scratch, name, left)


def _listed(project: Any, name: str, left: Sequence[tuple[str, str]]
            ) -> tuple[list[list[str]], Halt | None]:
    """What would run: the first as its form is now, the later ones by name, since what they are
    suggested is read from what is made before them; and the halt known already, with what
    screening the records will find (`_foreseen`)."""
    rows = []
    for k, (stage, op_id) in enumerate(left):
        op = env._operation(op_id)
        try:
            if k == 0:
                form = _form(project, name, op)
                read = ', '.join(filter(None, str(form.values.get('source', '')).split('\n')
                                        + str(form.values.get('more', '')).split('\n')))
                why = joined((f'Reads {read}.' if read else '', *form.reasons))
            else:
                _answered(project, name, op)
                # a record has the channels its spectrum will have
                _one_way(project, _measured(project, name, ('psd', 'time_history'), op.id), op)
                why = 'Its values are suggested when it is reached.'
        except _Asks as asks:
            return rows, Halt(stage, asks.why, asks.supply)
        except ProtocolError as error:
            return rows, _refused(stage, op, error)
        rows.append([env.STAGE_LABELS[stage], op.title, op_id, '', why])
        if k == 0 and op_id in (SCREEN, SCREEN_SHOCKS):
            try:
                halt = _foreseen(project, name, op, left[1:])
            except ProtocolError as error:
                return rows[:-1], _refused(stage, op, error)
            if halt is not None:
                return rows, halt
    return rows, None


def _refused(stage: str, op: Operation, error: ProtocolError) -> Halt:
    return Halt(stage, f'{op.title} refused: {error}',
                f'Settle it in the form of {op.title}, or do the stage another way.')


def run_all_stages(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.run_all_stages`: each remaining stage by its own rules, a step each, as far as
    they go; without `keep`, what that would be."""
    name = params['derivation']
    record = project[name]
    if record.frozen:
        raise refused(f'{name} was issued as revision {record.revision} and takes no more '
                      'steps; start the next revision from it')
    _life, event = _event(project, name)
    if event is None:
        raise refused(f'the event {name} is of, {record.event} of {record.environment}, is not '
                      'in the project')
    kind = event['kind']
    left = _to_run(project, name, kind)
    unread = [source['object'] for source in event['sources'] if not _reads(source)]
    halt, rows = _blocked(project, name, left), []
    if not params['keep']:
        if halt is None:
            rows, halt = _listed(project, name, left)
    else:
        report = hook()
        for k, (stage, op_id) in enumerate(left):
            if halt is not None:
                break
            op = env._operation(op_id)
            try:
                if report is not None:
                    report(k, len(left))
                rows.append(_run(project, name, op))
            except _Asks as asks:
                halt = Halt(stage, asks.why, asks.supply)
            except ProtocolError as error:
                halt = _refused(stage, op, error)
            except Cancelled:
                halt = Halt(stage, 'it was stopped by whoever asked for it',
                            'Run it again to go on from here.')
            else:
                halt = _blocked(project, name, left[k + 1:])
    return _answer(name, params['keep'], rows, halt or _end(project, name, kind), unread)


def _answer(name: str, run: bool, rows: list[list[str]], halt: Halt, unread: Sequence[str]
            ) -> list[dict]:
    at = env.STAGE_LABELS[halt.stage]
    count = f'{count_of(len(rows), "step")}'
    why = halt.why.rstrip('.')
    sentence = (f'Ran {count} and stopped at {at}: {why}.' if run and rows else
                f'Nothing more could be run. It stands at {at}: {why}.' if run else
                f'Nothing was run. It would run {count} and stop at {at} at the latest: '
                f'{why}.')
    said = [v.row('Result', sentence, None, 'info'), v.row('Stopped at', at, None, 'warn'),
            v.row('Why', f'{why[:1].upper()}{why[1:]}.', None, 'info')]
    if halt.finding:
        said.append(v.row('Finding', unmarked(halt.finding), None, 'warn'))
    said.append(v.row('A person supplies', halt.supply, None, 'info'))
    if unread:
        said.append(v.row('Not read', f'{", ".join(unread)}: a model\'s prediction or a table is '
                          'added by a person, in the form of the stage that combines them.', None,
                          'warn'))
    found = [[env.STAGE_LABELS[each.stage], each.finding, each.clearing,
              'Yes' if accepts else 'No', each.id, each.words, why_not]
             for each, (accepts, why_not) in zip(halt.found, halt.accepts, strict=True)]
    return [v.reading(name, said),
            *([v.table('Findings that stop it', (
                'Stage', 'Finding', 'What clears it', 'Can be accepted', 'Id', 'Shown',
                'Why it cannot be accepted'), found)]
              if found else []),
            v.table('What it ran' if run else 'What it would run',
                    ('Stage', 'Done', 'Operation', 'Made', 'Because'), rows)]


OPERATIONS = all_whole((
    Operation(
        id=RUN_ALL, title='Run All Stages', workspace='specify',
        summary='Take a derivation on by the rules alone, with no model behind them: each stage '
                'left is run on the measured sources with what its own Suggest gives, and '
                'recorded with why. It stops at the findings that block an issue and that no '
                'stage still to run clears, at what no rule chooses, and ahead of accepting, '
                'signing and issuing, which are a person\'s. A preview lists what it would run '
                'and names what screening the records finds that will stop it.',
        params=(env.DERIVATION, Param('keep', 'Run and record', 'boolean', default=False)),
        outputs=('reading', 'table'), run=run_all_stages, edits=True,
        edits_when=lambda params: params['keep'], previews=True, previews_in_place=True,
        commits='keep'),
))
