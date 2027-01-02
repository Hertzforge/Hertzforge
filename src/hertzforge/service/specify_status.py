"""`project.derivation_status`: where a derivation stands, as data, in one read.

What the Specify workspace draws, for a client that reads and does not look: the stage states
and what waits for a person (`project.derivation_stages`), the open findings with how much each
matters and what clears it (`project.open_findings`), and the values the Suggest buttons of the
forms offered next would fill in, each with its reason. Nothing here is worked out that the
workspace does not show, and nothing is changed."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from hertzforge.core.brought_in import says, waits
from hertzforge.core.derivation import DerivationRecord, since_issue
from hertzforge.core.derivation_inputs import agent_waiting
from hertzforge.core.environment import Environment, nothing_changes
from hertzforge.core.specify_findings import SEVERITIES
from hertzforge.core.wording import count_of

from . import display_units, projects
from . import ops_environment as env
from .descriptors import REQUIRED, Operation
from .ops_specify_issue import list_findings
from .ops_specify_redo import undoes
from .protocol import ProtocolError, bad_request, refused
from .step_facts import facts_of

_SEVERITY = {words: severity for severity, words in SEVERITIES.items()}
_STAGE = {label: stage for stage, label in env.STAGE_LABELS.items()}
#: the two acts that end a derivation, a person's alone
ACCEPT, ISSUE = 'project.accept_derivation_finding', 'project.issue_derivation'


def _suggest(project: Any, method: str, form: Mapping[str, Any]) -> dict[str, Any]:
    """What a Suggest button answers for a form: the value and the reason."""
    from . import ops_specify_shock, ops_specify_tones
    from .ops_specify_random import suggest_breakpoints

    if method in ops_specify_tones.SUGGESTIONS:
        return ops_specify_tones.SUGGESTIONS[method](project, form)
    if method in ops_specify_shock.SUGGESTIONS:
        return ops_specify_shock.SUGGESTIONS[method](project, form)
    if method == 'project.suggest_breakpoints':
        return suggest_breakpoints(project, form)
    if method == 'project.suggest_cross_terms':
        from .ops_specify_mimo import suggest_cross_terms

        said = suggest_cross_terms(project, form)
        if said['suggested'] is None:
            raise refused(said['reason'])
        return said
    if method == 'project.suggest_combination':
        from .ops_specify_mimo import suggest_combination

        said = suggest_combination(project, form)
        if said['suggested'] is None:
            raise refused(said['reason'].removeprefix('Left as it is. '))
        return said
    if method == 'project.suggest_events':
        from .ops_specify_mimo import suggest_events

        return suggest_events(project, form)
    state = projects.OpenProject(project)
    if method == 'project.suggest_controls':
        return projects.suggest_controls(state, form)
    return projects.specify_suggestion(state, method, form)


def _form(project: Any, op: Operation, name: str) -> dict[str, str]:
    """The form as it stands when it is opened in this derivation: the derivation, and for each
    object asked for the last one the derivation made of a kind it takes."""
    record = project[name]
    made = [entry['name'] for step in reversed(record.steps) for entry in step['produced']
            if entry['name'] in project]
    out = {}
    for param in op.params:
        if param.name == 'derivation':
            out[param.name] = name
        elif (param.kinds or param.verb) and param.default is REQUIRED:
            last = next((each for each in made if projects.takes(project, param, each)), None)
            if last is not None:
                out[param.name] = last
    return out


def _suggestions(project: Any, name: str, stage: str, offered: list[str]) -> list[dict[str, Any]]:
    out = []
    for op_id in offered:
        op = env._operation(op_id)
        for param in op.params:
            if param.suggest is None:
                continue
            form = _form(project, op, name)
            said = {'stage': stage, 'operation': op_id, 'param': param.name,
                    'method': param.suggest, 'form': form}
            try:
                out.append({**said, **_suggest(project, param.suggest, form)})
            except ProtocolError as error:
                out.append({**said, 'value': None, 'reason': f'Not yet: {error}'})
    return out


def _of_event(project: Any, record: DerivationRecord) -> list[dict[str, Any]]:
    """The values an agent chose of the event and its sources that no person has approved, as the
    values of a step are listed; `of` names the event or the source, and `step` is null."""
    life = project.get(record.aliases.get(record.environment, record.environment))
    event = None if not isinstance(life, Environment) else next(
        (each for each in life.events if each['name'] == record.event), None)
    if event is None or record.frozen:
        return []
    held = {record.event: event, **{each['object']: each for each in event['sources']}}
    agents = {(of, value): chosen.get('name')
              for of, value, chosen in life._choices(record.event)}
    return [{'step': None, 'of': of, 'param': value,
             'value': held[of].get('class' if value == 'source_class' else value),
             'agent': agents[of, value]} for of, value in life.unapproved(record.event)]


def _elsewhere(project: Any, record: DerivationRecord) -> list[dict[str, Any]]:
    """The same of each derivation this one rests on, whose name each has as its `derivation`: they
    are approved with this one, by who issues it."""
    if record.frozen:
        return []
    return [{**each, 'derivation': held.derivation}
            for held in agent_waiting(project, record, None)
            for each in _of_steps(held.record, held.steps) + (
                _of_event(project, held.record) if held.values else [])]


def _of_steps(record: DerivationRecord, chosen: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """The values an agent chose of a derivation's steps, each (step, param) of `chosen`."""
    steps = record.steps
    return [{'step': k + 1, 'param': param, 'value': steps[k]['params'].get(param),
             'agent': steps[k]['chosen'].get(param, steps[k].get('recorded_by', {})).get('name')}
            for k, param in chosen]


def _to_confirm(project: Any, record: Any) -> list[dict[str, Any]]:
    """What an agent imported that this derivation rests on and a person has not confirmed."""
    name = next(name for name, each in project.items() if each is record)
    return [{'operation': 'project.confirm_brought_in', 'finding': None, 'object': each,
             'or': says(project[each])}
            for each in (name, record.aliases.get(record.environment, record.environment))
            if waits(project.get(each))]


def status(project: Any, name: str, suggestions: bool = True) -> dict[str, Any]:
    """Where the derivation `name` stands (`schema/PROTOCOL.md`, `project.derivation_status`)."""
    record = project.get(name)
    if not isinstance(record, DerivationRecord):
        held = [each for each, obj in project.items() if isinstance(obj, DerivationRecord)]
        raise refused((f'the project has no derivation {name!r}' if name else
                       'name the derivation') + (
            f'; it has {", ".join(held)}' if held else
            '; it has none yet: start one with Start Derivation (project.start_derivation)'))
    with nothing_changes():
        stages, waiting, *_rest = env.stages(
            project, {'derivation': name, 'environment': '', 'event': ''})
        reading, found, *history = list_findings(project, {'derivation': name})
        changed = since_issue(record, project) if record.frozen else []
    rows = [{'stage': _STAGE[label], 'state': state, 'summary': summary,
             'operations': [each for each in offered.split(', ') if each],
             'waiting': int(count or 0), 'opens_on': opens or None}
            for label, state, summary, offered, count, opens in stages['rows']]
    findings = [{'id': where[-7], 'stage': _STAGE[stage], 'severity': _SEVERITY[matters],
                 'finding': finding, 'said': where[-6], 'of_this_kind': where[-8],
                 'effect': effect, 'clears': clears, 'can_be_accepted': accepts == 'Yes',
                 'why_not_accepted': where[-4],
                 'steps': [int(k) for k in where[-5].split(', ') if k],
                 'offers': json.loads(where[-3] or '[]'),
                 'opens': json.loads(where[-2] or '[]'),
                 'field': json.loads(where[-1] or 'null')}
                for stage, matters, finding, effect, clears, accepts, *where in found['rows']]
    blocks = [each for each in findings if each['severity'] == 'blocks']
    clears = {each['finding']: each['clears'] for each in findings}
    # the stages in work, and the one after the last begun
    # (one that only waits for a person has no step, and nothing said of one)
    begun = max((k for k, each in enumerate(rows) if each['summary']), default=-1)
    now = [each for k, each in enumerate(rows)
           if each['state'] in (env.IN_WORK, env.NEEDS_A_PERSON) or k == begun + 1]
    out: dict[str, Any] = {
        'units': display_units.shown(), 'derivation': name,
        'environment': record.environment, 'event': record.event,
        'issued': None if not record.frozen else {
            'revision': record.revision, 'by': record.issued['by'], 'inputs_changed': changed,
            'superseded_by': next((each['superseded_by'] for life in project.values()
                                   if isinstance(life, Environment) for each in life.issues(project)
                                   if each['derivation'] == name), None)},
        'can_be_issued': reading['rows'][0]['value'], 'stages': rows, 'findings': findings,
        'superseded': [{'id': digits, 'stage': _STAGE[stage], 'finding': finding,
                        'steps': [int(k) for k in of.split(', ')], 'by_step': int(by)}
                       for table in history for stage, finding, of, by, digits, _shown in table['rows']],
        'facts': facts_of(record.steps), 'undo': undoes(project, name),
        'to_approve': [*_of_steps(record, record.unapproved()), *_of_event(project, record),
                       *_elsewhere(project, record)],
        'for_a_person': _to_confirm(project, record) if record.frozen else [
            *_to_confirm(project, record),
            *({'operation': ACCEPT, 'finding': finding, 'or': clears.get(finding, action)}
              for _stage, finding, action, accepts, *_ in waiting['rows'] if accepts == 'Yes'),
            *({'operation': None, 'finding': finding, 'or': clears.get(finding, action)}
              for _stage, finding, action, accepts, *_ in waiting['rows'] if accepts != 'Yes'),
            {'operation': ISSUE, 'finding': None,
             'or': ('No step has made anything to issue yet'
                    if not any(step['produced'] for step in record.steps) else
                    f'{count_of(len(blocks), "finding")} to settle first' if blocks
                    else 'Look at it, and issue it')}]}
    if suggestions:
        out['suggestions'] = [] if record.frozen else [
            said for each in now
            for said in _suggestions(project, name, each['stage'], each['operations'])]
    return out


def request(state: projects.OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """Answer `project.derivation_status` `{derivation, suggestions?}`."""
    given = params.get('suggestions', True)
    if not isinstance(params.get('derivation'), str) or not isinstance(given, bool):
        raise bad_request('project.derivation_status takes "derivation", its name, and '
                          '"suggestions", true or false')
    return status(projects._open(state, 'project.derivation_status').project,
                  params['derivation'], given)
