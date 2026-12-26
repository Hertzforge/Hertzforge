"""The operations that measure a derivation in a project: whether it can be issued, whether what
it issued replays, whether a tailored revision is inside its policy, and whether a module's seed
is what was issued. As the operations on a run (`checks`), each gives rows of named numbers and
judges nothing, and none changes the project or its file.

A yes or no is the number 1 or 0. What the numbers rest on is in each row's context."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

import numpy as np

from .checks import CheckError, Measured, Row
from .data import ProjectData, RunData

Read = RunData | ProjectData
#: how many findings or other texts a row's context lists
LISTED = 20
#: the level difference said where a setup reads back at other frequencies, in dB
NOT_THE_SAME = 1e9


def _project(data: Read) -> Any:
    if not isinstance(data, ProjectData):
        raise CheckError('this measures a derivation in a project, not a run')
    return data.project


def _text(params: Mapping[str, Any], name: str) -> str:
    value = params.get(name) or ''
    if not isinstance(value, str):
        raise CheckError(f'parameter {name!r} is text')
    return value


def _derivation(project: Any, params: Mapping[str, Any], issued: bool | None) -> tuple[str, Any]:
    """The derivation the parameter names, or the only one there is; `issued` says which kind
    counts when none is named."""
    from hertzforge.core.derivation import DerivationRecord

    name = _text(params, 'derivation')
    held = {key: obj for key, obj in project.items() if isinstance(obj, DerivationRecord)}
    if name:
        if name not in held:
            raise CheckError(f'the project has no derivation {name!r}')
        return name, held[name]
    those = [key for key, obj in held.items() if issued is None or obj.frozen == issued]
    if len(those) != 1:
        kind = {None: '', True: 'issued ', False: 'open '}[issued]
        raise CheckError(f'name the derivation: the project has {len(those)} {kind}ones'
                         + (f' ({", ".join(those)})' if those else ''))
    return those[0], held[those[0]]


def _now(record: Any, name: str) -> str:
    """What an object an issued record names is called now."""
    return record.aliases.get(name, name)


def _not_made(record: Any, made: str | None, ends: list[str]) -> str:
    """Why a derivation has no specification to issue yet; '' when it has."""
    from hertzforge.core.derivation import STAGES
    from hertzforge.service.ops_specify_flow import BESIDE, REACHES

    def names(step: Mapping[str, Any]) -> list[str]:
        return [_now(record, entry['name']) for entry in step['produced']]

    steps = record.steps
    if not steps:
        return 'no step is recorded'
    if made is None:
        return (f'it ends in several specifications ({", ".join(ends)}); go on from one, or name '
                'the one to issue'
                if ends else 'no step has made a specification that is in the project')
    at = max(k for k, step in enumerate(steps) if made in names(step))
    reached = STAGES.index(REACHES.get(steps[at]['operation'], steps[at]['stage']))
    for k, step in enumerate(steps[at + 1:], at + 2):
        if (step['produced'] and step['operation'] not in BESIDE
                and STAGES.index(step['stage']) < reached):
            return (f'step {k} made {", ".join(names(step))} after {made} was made, at an earlier '
                    'stage; run the stages after it again')
    return ''


def derivation_ready(data: Read, params: Mapping[str, Any], inputs: Mapping[str, Read]) -> Measured:
    """One row (group `derivation`): `open` 1 for a derivation not issued yet, `made` 1 when it has
    the one specification an issue takes and no step at an earlier stage was run again after it,
    and `blocking`, the findings that stop an issue and that a person settles or accepts first.
    What an agent chose is not among them: a person approves it as they issue, and the context
    lists it. Each measure that holds the issue back says why."""
    from hertzforge.core.derivation import ends_of_chain, open_findings
    from hertzforge.core.environment import Environment
    from hertzforge.project import _ISSUED_KINDS

    project = _project(data)
    name, record = _derivation(project, params, issued=False)
    life = project.get(_now(record, record.environment))
    life = life if isinstance(life, Environment) else None
    event = None if life is None else next(
        (each for each in life.events if each['name'] == record.event), None)
    # as `Project.issue_derivation`, which asks a person where there are several
    ends = [each.name for each in ends_of_chain(project, record, _ISSUED_KINDS)]
    made = ends[0] if len(ends) == 1 else None
    blocks = [each for each in open_findings(project, record, life, event, made)
              if each.severity == 'blocks']
    # as `Project.issue_derivation`: approving what an agent chose settles these, nothing else
    approved = [each for each in blocks if each.kind == 'agent_chose'
                and not record.frozen]
    left = [each for each in blocks if each not in approved]
    steps = record.steps
    lacking = _not_made(record, made, ends)
    row = Row(1, name, 'derivation',
              {'open': float(not record.frozen), 'blocking': float(len(left)),
               'made': float(not lacking)},
              data={'findings': [each.finding for each in left[:LISTED]],
                    'made': [] if made is None else [made],
                    'approve_on_issuing': [each.finding for each in approved]})
    if record.frozen:
        row.why['open'] = f'{name} was issued as revision {record.revision}'
    if lacking:
        row.why['made'] = lacking
    if left:
        row.why['blocking'] = '; '.join(each.finding for each in left[:LISTED])
    return Measured([row], {'derivation': name, 'event': record.event, 'steps': len(steps)})


def _inputs_since(record: Any, project: Any) -> list[str]:
    from hertzforge.core.derivation import since_issue, since_said

    return since_said(since_issue(record, project))


def derivation_replays(data: Read, params: Mapping[str, Any], inputs: Mapping[str, Read]
                       ) -> Measured:
    """The recorded operations run again on copies. One row for the derivation (group
    `derivation`): `issued` 1 for an issued one, `as_issued` 1 when it and its specification are
    what the service life lists, and `matches` 1 when every step gave what was recorded. One row
    per step (group `step`): `as_recorded`, absent for a step no operation runs again."""
    from hertzforge.core.derivation import BY_HAND, IN_PLACE, NOT_COMPARED, replay
    from hertzforge.core.environment import Environment
    from hertzforge.core.fingerprint import IDENTICAL, UNCONFIRMED, WITHIN
    from hertzforge.service import acting
    from hertzforge.service.ops_environment import _unconfirmed_only

    project = _project(data)
    name, record = _derivation(project, params, issued=True)
    said = replay(project, record)
    life = project.get(_now(record, record.environment))
    revision = life.revision_of(name) if isinstance(life, Environment) else None
    state = (['No service life lists it'] if revision is None
             else [*life.issued_state(revision, project), *_inputs_since(record, project)])
    rows = [Row(0, name, 'derivation',
                {'issued': float(record.frozen), 'as_issued': float(not state)},
                data={'not_as_issued': state, 'to_the_bit': bool(said['identical']),
                      'record_sha256': record.sha256,
                      'inputs_changed': [each['name'] for each in said['inputs']
                                         if not each['matches']][:LISTED]})]
    if not record.frozen:
        rows[0].why['issued'] = f'{name} is not issued; a person issues it'
    if state:
        rows[0].why['as_issued'] = '; '.join(state)
    if _unconfirmed_only(said):
        rows[0].why['matches'] = 'a step or an input cannot be confirmed here; nothing differs'
        if acting.agent() is not None:
            # a person's step is not run again for an agent, and is for a person
            rows[0].why['matches'] += ('. Tell the person: that they can run this check at the '
                                       'station, where the steps only a person may take are run '
                                       'again too')
    else:
        rows[0].measures['matches'] = float(said['matches'])
        if not said['matches']:
            changed = rows[0].data['inputs_changed']
            rows[0].why['matches'] = (f'changed since: {", ".join(changed)}' if changed
                                      else 'a step gave something else than was recorded')
    for each in said['steps']:
        row = Row(each['step'] + 1, each['operation'], 'step',
                  data={'status': each['status'], 'stage': each['stage']})
        if each['status'] in (NOT_COMPARED, IN_PLACE, UNCONFIRMED, BY_HAND):
            row.why['as_recorded'] = each['why'] or each['status'].replace('_', ' ')
        else:
            row.measures['as_recorded'] = float(each['status'] in (IDENTICAL, WITHIN))
            if each['why']:
                row.data['why'] = each['why']
            if not row.measures['as_recorded']:
                row.why['as_recorded'] = each['why'] or each['status'].replace('_', ' ')
        rows.append(row)
    return Measured(rows, {'derivation': name, 'revision': record.revision,
                           'tolerance': said['tolerance'], 'steps': len(said['steps'])})


def _since_made(project: Any, record: Any, k: int, made_as: str) -> str:
    """What became of the specification step `k` made, in words: the later steps that made it
    again, or that it was changed by none."""
    from hertzforge.core.environment import content_hash

    later = [f'step {at} ({step["note"] or step["operation"]})'
             for at, step in enumerate(record.steps[k:], k + 1)
             if made_as in [_now(record, entry['name']) for entry in step['produced']]]
    if later:
        return f'{made_as} was changed after step {k} notched it, by {", ".join(later[:LISTED])}'
    then = record.steps[k - 1]['produced'][0]['sha256']
    if content_hash(project[made_as]) != then:
        return (f'{made_as} was changed after step {k} notched it, by no step this derivation '
                'records')
    return f'{made_as}, as step {k} made it, is not what its notches give now'


def tailoring_in_policy(data: Read, params: Mapping[str, Any], inputs: Mapping[str, Read]
                        ) -> Measured:
    """Each Tailor Notches step of a derivation, its notches worked out again from what it read.
    One row per step (group `tailoring`): `policy_named` 1 when it was made under a signed policy,
    `inputs_as_read` 1 when the model, the specification and the policy are the ones it read,
    `as_worked_out` 1 when the specification it made is the one it read with those notches in it,
    `refused` how many times the policy refuses them together. One row per notch (group `notch`):
    `refused`, by the policy, on its own."""
    from hertzforge.core import tailoring as tl
    from hertzforge.core.environment import content_hash
    from hertzforge.service import ops_specify_tailor as ops
    from hertzforge.service.protocol import ProtocolError

    project = _project(data)
    name, record = _derivation(project, params, issued=None)
    steps = [(k, step) for k, step in enumerate(record.steps, 1)
             if step['operation'] == ops.NOTCHES and not step.get('by_hand')]
    if not steps:
        raise CheckError(f'{name} has no step that notched a specification')
    rows: list[Row] = []
    policies = []
    for k, step in steps:
        now = {entry['param']: _now(record, entry['name']) for entry in step['reads']}
        made_as = _now(record, step['produced'][0]['name'])
        gone = [each for each in (*now.values(), made_as) if each not in project]
        if gone:
            raise CheckError(f'{", ".join(gone)}, of step {k}, is not in the project')
        changed = [now[entry['param']] for entry in step['reads']
                   if content_hash(project[now[entry['param']]]) != entry['sha256']]
        row = Row(k, name, 'tailoring', {
            'policy_named': float('policy' in now),
            'inputs_as_read': float(not changed)}, data={'policy': now.get('policy')})
        rows.append(row)
        if 'policy' not in now:
            row.why['policy_named'] = f'step {k} named no policy'
        if changed:
            row.why['inputs_as_read'] = f'changed since step {k} read it: {", ".join(changed)}'
        # with no derivation named, nothing comes from what an earlier run kept
        try:
            notches = ops._worked_notches(project, {**step['params'], **now, 'derivation': ''})[2]
        except (ProtocolError, ValueError) as error:
            raise CheckError(f'step {k} cannot be worked out again: {error}') from None
        row.data['notches'] = len(notches)
        spec, made = project[now['specification']], project[made_as]
        want = tl.notched(spec, notches)
        row.measures['as_worked_out'] = float(
            np.array_equal(want.abscissa, made.abscissa)
            and np.shape(want.ordinate) == np.shape(made.ordinate)
            and np.allclose(want.ordinate, made.ordinate, rtol=1e-9, atol=0.0, equal_nan=True))
        if not row.measures['as_worked_out']:
            row.why['as_worked_out'] = _since_made(project, record, k, made_as)
        if 'policy' not in now:
            row.why['refused'] = 'no policy to hold its notches to'
            continue
        policy = project[now['policy']]
        if policy.not_standing:
            row.why['refused'] = (f'no standing policy: {now["policy"]} was '
                                  f'{policy.not_standing}')
            continue
        policies.append({'name': now['policy'], 'sha256': policy.sha256, 'says': policy.describe()})
        said = policy.refuses(notches)
        row.measures['refused'] = float(len(said))
        row.data['why'] = said[:LISTED]
        if said:
            row.why['refused'] = '; '.join(said[:LISTED])
        for notch in notches:
            alone = policy.refuses([notch])
            rows.append(Row(k, notch.gauge, 'notch', {'refused': float(len(alone))}, data={
                'from_hz': notch.start, 'to_hz': notch.stop, 'depth_db': notch.depth_db,
                'octaves': notch.octaves, 'why': alone},
                why={'refused': '; '.join(alone)} if alone else {}))
    return Measured(rows, {'derivation': name, 'policies': policies})


def _levels_apart(spec: Any, part: Mapping[str, Any], channel: str, tones: Any = None
                  ) -> float | None:
    """The largest difference in dB between the levels a seed fills and the specification's, for
    the modules whose setup reads back as one, with those of the `tones` it was issued with where
    the module plays them; None for another module."""
    from hertzforge.io import seeds
    from hertzforge.io import setup_convert as sc

    filled = {each['path']: each['value'] for each in part['sets']}
    apart = 0.0
    per = 10.0                              # a density; an amplitude's decibels are of 20
    if part['module'] == 'random':
        back = sc.specification_from_random_profile(
            {'breakpoints': filled['profile.breakpoints']}, ['1Z+'])
        if np.shape(back.abscissa) != np.shape(spec.abscissa) \
                or not np.allclose(back.abscissa, spec.abscissa, rtol=sc.TOLERANCE):
            return NOT_THE_SAME
        dofs = [str(each) for each in spec.response_dof]
        at = dofs.index(channel) if channel in dofs else 0
        want, got = np.real(np.asarray(spec.ordinate)[at]), np.real(np.asarray(back.ordinate)[0])
    elif part['module'] in ('mimo_random', 'mimo_mixed'):
        autos = [k for k in range(spec.num_records)
                 if spec.response_dof[k] == spec.reference_dof[k]]
        back = sc.specification_from_mimo_reference(
            filled['reference'], [spec.response_dof[k] for k in autos])
        held = {(back.response_dof[k], back.reference_dof[k]): np.asarray(back.ordinate)[k]
                for k in range(back.num_records)}
        want = np.real(np.asarray(spec.ordinate)[autos])
        # a reference holds the lines of its band alone, and the specification is zero outside
        lines = [int(np.argmin(np.abs(np.asarray(spec.abscissa) - f))) for f in back.abscissa]
        if not np.allclose(np.asarray(spec.abscissa)[lines], back.abscissa, rtol=sc.TOLERANCE) \
                or np.any(np.delete(want, lines, axis=1) > 0):
            return NOT_THE_SAME
        want = want[:, lines]
        got = np.real([held[spec.response_dof[k], spec.reference_dof[k]] for k in autos])
    elif part['module'] == 'mimo_sine':
        controls = seeds.apply({'channels': {'controls': []}}, part['sets'])['channels']['controls']
        rows = [each['profile']['rows'] for each in controls]
        (tone,) = spec.tones
        order = np.argsort(tone.frequency, kind='stable')
        want, per = np.asarray(tone.amplitude)[order].T, 20.0
        scale = sc.SINE_QUANTITIES[spec.ordinate_dim][1]
        got = scale * np.array([[row['value'] for row in each] for each in rows])
    elif part['module'] == 'mimo_shock':
        controls, per = filled['target']['controls'], 20.0
        want = np.real(np.asarray(spec.ordinate))
        got = sc.G * np.array([np.array(each['target']['points'])[:, 1] for each in controls])
    elif part['module'] == 'mimo_twr':
        want = np.abs(np.asarray(spec.ordinate))
        back = sc.transient_from_reference_set(part['imports'][0]['params']['path'],
                                               part['controls'])
        # a waveform is judged on its own scale: a sample near zero has no level of its own
        peak = float(np.max(want))
        if np.shape(back.ordinate) != np.shape(want):
            return NOT_THE_SAME
        return float(20 * np.log10(1 + np.max(np.abs(back.ordinate - np.real(spec.ordinate)))
                                   / peak))
    else:
        return None
    if np.shape(got) != np.shape(want):
        return NOT_THE_SAME
    if part['module'] == 'mimo_mixed' and tones is not None:
        _, back = sc.specifications_from_mimo_mixed(filled['reference'], filled['parts'],
                                                    part['controls'])
        columns = [[str(dof) for dof in tones.response_dof].index(dof) for dof in part['controls']]
        ratio = [one.amplitude / two.amplitude[:, columns]
                 for one, two in zip(back.tones, tones.tones, strict=True)]
        apart = float(np.max(np.abs(20 * np.log10(ratio))))
    full = want > 0
    if np.any((got > 0) != full):
        return NOT_THE_SAME
    return float(np.max(np.abs(per * np.log10(got[full] / want[full])), initial=apart))


def seed_as_issued(data: Read, params: Mapping[str, Any], inputs: Mapping[str, Read]) -> Measured:
    """What an issued specification fills of a module's setup, against what was issued. One row
    (group `seed`): `issued` 1 when a service life lists it, `as_issued` 1 when it and its
    derivation are as they were then, with what it rests on that changed since as a note
    (`inputs_changed_since_issue`), `latest` 1 when no later revision stands, and `level_db`,
    the largest difference of the levels where the module's setup reads back as a specification.
    With `setup`, a setup saved in the project, one row per value the seed fills (group
    `setting`): `as_seeded` 1 when the setup holds it."""
    from hertzforge.core.test_setup import TestSetup
    from hertzforge.io import seeds

    project = _project(data)
    name, module = _text(params, 'specification'), _text(params, 'module')
    if name not in project:
        raise CheckError(f'name the specification: the project has no {name!r}')
    record = params.get('record', 1)
    if isinstance(record, bool) or not isinstance(record, (int, float)) or record < 1:
        raise CheckError('parameter \'record\' is a whole number from 1')
    issue = seeds.issue_of(project, name)
    tones = _text(params, 'tones') or (seeds.tones_with(project, name)
                                       if module in seeds.WITH_TONES else None)
    try:
        part = seeds.seed(project, name, module, channel=_text(params, 'channel') or None,
                          record=int(record) - 1, units=_text(params, 'units') or None,
                          tones=tones)
    except (seeds.SeedRefused, KeyError) as error:
        if issue is None or not issue['state']:
            raise CheckError(f'{module} takes no seed from {name}: {error}') from None
        part = None                       # refused for what changed since, which is the answer
    row = Row(0, name, 'seed', {
        'issued': float(issue is not None),
        'as_issued': float(issue is not None and not issue['state'])},
        data={'object_sha256': seeds.checksum(project[name]),
              'not_as_issued': [] if issue is None else issue['state'],
              # a note: the seed is still what was issued
              'inputs_changed_since_issue': [] if issue is None else issue['inputs_changed']})
    if issue is None:
        row.why.update(dict.fromkeys(('issued', 'as_issued', 'latest'),
                                     f'no service life lists {name} as issued'))
    elif issue['state']:
        row.why['as_issued'] = '; '.join(issue['state'])
    if issue is not None:
        row.measures['latest'] = float(issue['latest'] == issue['revision'])
        row.data.update({key: issue[key] for key in ('environment', 'event', 'revision', 'record',
                                                     'record_sha256', 'latest')})
        if not row.measures['latest']:
            row.why['latest'] = (f'{name} is revision {issue["revision"]}, and revision '
                                 f'{issue["latest"]} was issued after it')
    if part is None:
        row.why['level_db'] = 'no module is given what changed since it was issued'
        return Measured([row], {'specification': name, 'module': module})
    apart = _levels_apart(project[name], part, _text(params, 'channel'),
                          project[tones] if tones else None)
    stored = _stored(part)
    seeds.discard(part)
    if apart is None:
        row.why['level_db'] = (
            'a Playback drive is written only when a draft takes the seed' if module == 'playback'
            else f'a {module} setup does not read back as a specification here')
    else:
        row.measures['level_db'] = apart
        if apart == NOT_THE_SAME:
            row.data['level'] = 'at other frequencies, or zero in one alone'
        # read where the measure fails, and only there
        row.why['level_db'] = (
            f'the {module} setup reads back at other frequencies, or zero in one alone'
            if apart == NOT_THE_SAME else
            f'the {module} setup reads back up to {apart:.3g} dB from the specification')
    rows, setup = [row], _text(params, 'setup')
    if setup:
        held = project.get(setup)
        if not isinstance(held, TestSetup) or held.module != module:
            raise CheckError(f'the project has no {module} setup called {setup!r}')
        # applying the seed leaves a setup that holds it as it is
        for k, each in enumerate(part['sets'], 1):
            same = _same(held.config, seeds.apply(held.config, [each]))
            rows.append(Row(k, each['path'], 'setting', {'as_seeded': float(same)},
                            why={} if same else {
                                'as_seeded': f'{setup} holds another value than {name} fills'}))
        for each in part['imports']:
            kept = _member(held.config, each['set'])
            row = Row(len(rows), each['set'], 'setting')
            if not kept:
                row.measures['as_seeded'] = 0.0
                row.why['as_seeded'] = f'{setup} holds none'
            elif stored is not None:
                row.measures['as_seeded'] = float(kept == stored)
                if kept != stored:
                    row.why['as_seeded'] = f'{setup} holds another than {name} fills'
            else:
                row.why['as_seeded'] = ('the setup holds what a service stored, by its hash, '
                                        'which nothing here compares')
            rows.append(row)
    return Measured(rows, {'specification': name, 'module': module, 'setup': setup or None,
                           'typed_by_the_operator': [each['path'] for each in part['protective']],
                           'fills': len(part['sets']) + len(part['imports'])})


def _stored(part: Mapping[str, Any]) -> str | None:
    """The hash of the reference set a seed wrote, or None where a service makes what it asks
    for."""
    from hertzforge.io.drive_convert import read_reference

    paths = [each['params']['path'] for each in part['imports'] if 'path' in each['params']]
    return read_reference(paths[0]).sidecar['sha256'] if paths else None


def _member(config: Any, path: str) -> Any:
    for key in path.split('.'):
        config = config.get(key) if isinstance(config, Mapping) else None
    return config


def _same(one: Any, two: Any) -> bool:
    return json.dumps(one, sort_keys=True, default=str) == json.dumps(two, sort_keys=True,
                                                                      default=str)


#: the operations this module adds to `checks.OPERATIONS`
OPERATIONS: dict[str, Callable[..., Measured]] = {
    'derivation_ready': derivation_ready,
    'derivation_replays': derivation_replays,
    'tailoring_in_policy': tailoring_in_policy,
    'seed_as_issued': seed_as_issued,
}
