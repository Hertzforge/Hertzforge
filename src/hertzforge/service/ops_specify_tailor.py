"""Tailoring a derivation to a measured model of the test article, and the series of tests that
comes of it: the operations over `core.article_model`, `core.tailoring` and `core.test_series`.

An issued specification is never edited: tailoring starts the next revision of its derivation,
keeps the steps up to where the model comes in, and records its own after them. Attaching the
model, notching, holding the drives to the station and predicting the gauges are each a step, so
each can be read, questioned and replayed. The steps kept are not run again, and what a tailoring
works out through a model is held (`CACHE`) by the content of what it was worked out from, so only
what a changed model touches is worked out again. A replay works everything out afresh.

An agent tailors only inside a policy a person signed. Its choices are recorded as its own, with the
policy as their basis and nobody's approval. Outside it, it is refused; a person may go on, and
what is outside is a finding to accept before an issue."""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import numpy as np

from hertzforge.core import article_model as am
from hertzforge.core import series_envelope as se
from hertzforge.core import sine_environment as sn
from hertzforge.core import tailoring as tl
from hertzforge.core import tailoring_classes as tc
from hertzforge.core import test_series as ts
from hertzforge.core.article_model import ArticleModel
from hertzforge.core.brought_in import WAITS, says, waits
from hertzforge.core.canonical import choice, shared_digest
from hertzforge.core.data import SIM, Psd
from hertzforge.core.derivation import (
    PEAKS_OVER,
    DerivationRecord,
    StageCache,
    accepts,
    asked_for,
    being_replayed,
    open_findings,
    run_through,
    since_said,
    time_on_test,
)
from hertzforge.core.drive_prediction import DURATION
from hertzforge.core.environment import PREDICTED, content_hash, nothing_changes
from hertzforge.core.fatigue import Q_RANGE
from hertzforge.core.ranges import digits, hertz, lasting, low_to_high
from hertzforge.core.reference_matrix import CROSS_NONE, CROSS_READING, ReferenceMatrix
from hertzforge.core.series_setup import MODULES
from hertzforge.core.sine import SineLevel, SineSweepSpecification
from hertzforge.core.specify_check import compared_as, from_drives
from hertzforge.core.tailored import tailoring_of
from hertzforge.core.tailoring import TailoringPolicy
from hertzforge.core.tailoring_policy import CLASS_SAID, CLASSES, SIGN_AGAIN, TWO_PEOPLE
from hertzforge.core.tailoring_policy import SAID as STATE_SAID
from hertzforge.core.test_series import PHASES, TERMS, TestSeries, no_setup, unresolved
from hertzforge.core.wording import Needs, at_revision, count_of, when_said
from hertzforge.units import si_factor

from . import acting, bring_in, typed_units
from . import views as v
from .descriptors import Column, Operation, Option, Param, Resolved
from .made_names import after
from .ops_environment import (
    INSIDE,
    Step,
    _edited,
    _op_title,
    _operation,
    _who,
    chosen_by,
    label_words,
    other_name,
    param_label,
    step_of,
)
from .ops_specify_mimo import _estimate_rows, _of_core, drive_estimate, matrix_views
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .series_hold import life_of, not_held, person_takes_out, unsigned_first
from .station_limits import lasts_otherwise
from .waterfalls import unit_text
from .whole_steps import all_whole

ATTACH = 'project.attach_article_model'
NOTCHES = 'project.tailor_notches'
FEASIBILITY = 'project.tailor_feasibility'
RESPONSE = 'project.tailor_response'
CONTROLS = 'project.tailor_controls'
REFERENCE = 'project.tailor_reference'
LEVELS = 'project.tailor_levels'
#: what maps a field to the control points (`ops_specify_mimo`)
MAPPING = 'project.expand_field'
#: the steps of a tailoring, in order
#: a swept sine profile's own notch (`ops_specify_sine`)
SINE_NOTCH = 'project.notch_sine'
STEPS = (ATTACH, NOTCHES, FEASIBILITY, RESPONSE)
#: the ones a person or an agent takes beside them, between the model and the notches
BESIDE = (CONTROLS, REFERENCE, LEVELS)
TAILOR = 'project.tailor_specification'

#: the two kinds of act a tailoring operation is: one that changes the specification or what it
#: rests on, and one that only reads it and says what it finds or predicts
CHANGES, CHECKS = 'changes', 'checks'
#: every operation that works on a derivation through an article model, by its kind. While the
#: first signature of a series does not stand, an agent is refused the changes (`_agent_stands`),
#: and a check says that nothing in it is agreed. A new one has to be put here before it runs;
#: docs/series-files.md lists the same
ACTS = {TAILOR: CHANGES, ATTACH: CHANGES, CONTROLS: CHANGES, REFERENCE: CHANGES,
        LEVELS: CHANGES, NOTCHES: CHANGES, FEASIBILITY: CHECKS, RESPONSE: CHECKS}

#: what was worked out through a model, by the content of what it was worked out from
CACHE = StageCache()

MODEL = Param('article_model', 'Article model', 'enum', options_from='objects:article_model')
SPECIFICATION = Param('specification', 'Specification', 'enum',
                      options_from='objects:specification|psd')
LEVEL = Param('level', 'Level of the model (-1: its highest)', 'integer', default=-1, min=-1,
              step=1)
POLICY = Param('policy', 'Tailoring policy', 'enum', options_from='objects:tailoring_policy',
               default='')
LIMITS = Param('limits', 'Response limits ("102Z+: 0.5")', 'string', default='', reads=(
    'a bare number is in the gauge\'s own unit in the article model, squared per hertz (g²/Hz for '
    'a gauge in g), whatever the project displays; or type the unit, "102Z+: 48 (m/s^2)^2/Hz"'))
CONTROL_SET = Param('controls', 'Control set (blank: the one chosen, or every control)', 'string',
                    default='')
TIME = Param('duration_s', 'Time the peaks are read over', 'number', unit='s', default=DURATION,
             min=1.0)
NAME = Param('name', 'Name', 'string', default='')
SERIES = Param('series', 'Test series', 'enum', options_from='objects:test_series')
TEST = Param('test', 'Test', 'string', picks='series.tests')
#: the fields of a test that can be cleared, each with its title
CLEARED = {'axis': 'Axis or configuration', 'levels': 'Levels', 'control_law': 'Control law',
           'pass_conditions': 'Pass conditions', 'note': 'Note', 'start_mode': 'How it is started',
           'recipes': 'Recipes'}
#: what a person says of a test
SAID = (Param('axis', 'Axis or configuration', 'string', default=''),
        Param('levels', 'Levels, in order (dB: seconds, ...)', 'string', default='', reads=(
            'a bare level is in dB and a bare time in s; or type the units, "0 dB: 10 min"')),
        Param('control_law', 'How the controls are made one level', 'string', default=''),
        Param('pass_conditions', 'Pass conditions, one a line', 'string', default='',
              multiline=True),
        Param('note', 'Note', 'string', default=''),
        Param('module', 'Module that runs it', 'enum', default='', options=(
            Option('', 'The only one that can, or as it is'),
            *(Option(name, title) for name, title in MODULES.items()))),
        Param('start_mode', 'How it is started', 'string', default=''),
        Param('recipes', 'Recipes that judge it (name version; ...)', 'string',
              default=''))
#: the terms of a series, each with its title in a form, its name on the tile of a series, which
#: cuts a long one off, and what each value does
TERM_WORDS = {
    'on_drifted': ('After a check that reads Drifted', 'On Drifted', {
        'step': 'Go on in steps', 'person': 'Stop for a person'}),
    'on_compared': ('After a check that reads Compared Only', 'On Compared Only', {
        'step': 'Go on in steps', 'person': 'Stop for a person'}),
    'run_by': ('Run by', 'Run by', {'person': 'A person', 'runner': 'A runner'})}


def _terms(defaults: Mapping[str, str], *first: Option) -> tuple[Param, ...]:
    """The three terms as they are asked for, `first` before what each may be."""
    return tuple(Param(term, title, 'enum', default=defaults[term], options=(
        *first, *(Option(value, words[value]) for value in TERMS[term])))
        for term, (title, _short, words) in TERM_WORDS.items())


#: how many times longer than its test an event lasts before a series remarks on it. This
#: project's own
FAR_LONGER = 2.0


LIMITS_HELP = ('A response limit is typed as a gauge and its density, "102Z+: 0.2", several '
               'apart by commas, in the gauge\'s own unit squared per hertz.')


NOTCH_BAND = '250-400; 12; 0.5; 102Z+; owner; basis'
CROSS_BAND = '20-2000; 0, 0.9; -90, 90'
CHANGE_BAND = '100-500; 3; 6'
#: who gives the two signatures of a series: no default, so that who signs has chosen it. The help
#: of each is what is signed, word for word
SIGNERS = Param('two_people', 'Who gives the two signatures of a series', 'enum', options=(
    Option('required', 'Two people', help=TWO_PEOPLE['required']),
    Option('not_required', 'One person may give both', help=TWO_PEOPLE['not_required'])))
#: what a policy says of each class, as it is typed
CLASS_PARAMS = (
    # nothing is allowed until a person chooses it
    *(Param(name, title, 'enum', default='not_allowed', options=tuple(
        Option(state, said[:1].upper() + said[1:], help=CLASS_SAID[name]) for state, said in STATE_SAID.items()
        if (name, state) != ('reshape', 'without_person')))
      for name, (title, _default) in CLASSES.items()),
    Param('controls', 'Gauges a control set may be chosen from', 'string', default=''),
    Param('response_share', 'Share of a gauge\'s limit, at most', 'number', default=1.0, min=0.0,
          max=1.0, step=0.05),
    Param('drive_share', 'Share of the station\'s limits, at most', 'number', default=1.0, min=0.0,
          max=1.0, step=0.05),
    Param('notch_bands', 'Notches agreed, a band a line (Hz; dB deep; octaves wide; limit '
          'channel; owner; basis)', 'string', default='', multiline=True, reads=(
              'a bare depth is in dB; or type the units, "20-60 Hz; 12 dB; 0.5 octaves"'),
          columns=(Column('Band, "250-400"', 'Hz'), Column('Deepest', 'dB'),
                   Column('Widest', 'octaves'), Column('Limit channel', optional=True),
                   Column('Owner'), Column('Basis', optional=True))),
    Param('cross_bands', 'Cross terms, a band a line (Hz; coherence; phase in degrees)', 'string',
          default='', multiline=True, columns=(
              Column('Band, "20-2000"', 'Hz'), Column('Coherence, least and most, "0, 0.9"'),
              Column('Phase, least and most, "-90, 90"', 'degrees', optional=True))),
    Param('match_gauges', 'Gauges to be matched', 'string', default=''),
    Param('change_bands', 'Levels, a band a line (Hz; dB up; dB down)', 'string', default='',
          multiline=True,
          reads='a bare change is in dB; or type it, "100-500 Hz; 3 dB; 6 dB"',
          columns=(Column('Band, "100-500"', 'Hz'), Column('Up, at most', 'dB'),
                   Column('Down, at most', 'dB'))))
#: the bounds each class takes, which hold nothing while it is not allowed
CLASS_BOUNDS = {'feasibility': ('controls', 'response_share', 'drive_share'),
                'notches': ('notch_bands', 'deepest_db', 'widest_octaves', 'most', 'never'),
                'reference': ('cross_bands',), 'reshape': ('match_gauges', 'change_bands')}


# ---- reading what was sent ------------------------------------------------------------------


def _pairs(text: str, what: str) -> list[tuple[str, float]]:
    """'a: 1, b: 2' as pairs."""
    out = []
    for each in text.replace('\n', ',').replace(';', ',').split(','):
        if not each.strip():
            continue
        left, _colon, right = each.rpartition(':')
        try:
            out.append((left.strip(), float(right)))
        except ValueError:
            left = ''
        if not left.strip():
            raise bad_request(f'{what} are pairs with a colon, apart by commas; {each.strip()!r} '
                              'is not one')
    return out


def _limits(text: str) -> dict[str, float]:
    pairs = _pairs(text, 'response limits')
    out = dict(pairs)
    if len(out) != len(pairs):
        raise bad_request('a gauge has two response limits')
    return out


def _bands(text: str) -> list[tuple[float, float]]:
    out = []
    for each in text.replace('\n', ',').split(','):
        if each.strip():
            try:
                low, high = (float(part) for part in each.split('-'))
            except ValueError:
                raise bad_request('bands are typed as "20-50, 300-320", in Hz') from None
            out.append((low, high))
    return out


def _levels(text: str) -> list[tuple[float, float]]:
    out = []
    for each in filter(str.strip, text.replace('\n', ',').replace(';', ',').split(',')):
        level, colon, time = each.partition(':')
        if not colon:
            raise bad_request('levels are pairs with a colon, "-12: 60, 0: 600" in dB and seconds; '
                              f'{each.strip()!r} is not one')
        out.append((typed_units.quantity(level, 'dB', 'Levels'),
                    typed_units.quantity(time, 's', f'Levels, the time at {level.strip()}')))
    return out


def _recipes(text: str) -> list[dict[str, Any]]:
    """The recipes typed, "specify.tailored_in_policy 1; ...", each with its digest: of the
    version named, or of the last when none is. One there is none of is kept with no digest, which
    is a finding of the test; with no version to keep, it is refused."""
    from hertzforge.recipes.recipe import find

    out = []
    for line in text.replace('\n', ';').split(';'):
        parts = line.replace(',', ' ').split()
        if not parts:
            continue
        try:
            version = int(parts[1]) if len(parts) > 1 else None
        except ValueError:
            version = 0
        if len(parts) > 3 or version == 0:
            raise bad_request('recipes are typed "specify.tailored_in_policy 1; ...", a name and a '
                              f'version apart by semicolons; {line.strip()!r} is not one')
        try:
            recipe = find(parts[0], version)
            version, digest = recipe.version, recipe.digest
        except LookupError as error:
            if version is None:
                raise bad_request(str(error)) from None
            digest = ''
        out.append({'name': parts[0], 'version': version,
                    'digest': parts[2] if len(parts) > 2 else digest})
    return out


def _level(params: Mapping[str, Any]) -> int | None:
    return None if params['level'] < 0 else int(params['level'])


# ---- a step of a tailoring ------------------------------------------------------------------


def _policy_of(project: Any, params: Mapping[str, Any]) -> TailoringPolicy | None:
    return project[params['policy']] if params['policy'] else None


def _judging(project: Any, params: Mapping[str, Any]) -> TailoringPolicy | None:
    """The policy a tailoring is judged by: the one named, where its signature stands."""
    policy = _policy_of(project, params)
    return None if policy is None or policy.not_standing else policy


def _not_standing(project: Any, params: Mapping[str, Any]) -> tuple[str, list[str]]:
    """What does not stand behind a tailoring, in words: the signature of the policy it names, and
    the first signature of each series with a test of the event its derivation is for."""
    policy = _policy_of(project, params)
    of_policy = '' if policy is None or not policy.not_standing else (
        f'{params["policy"]} was {policy.not_standing}')
    record = project.get(params.get('derivation') or '')
    if not isinstance(record, DerivationRecord):
        return of_policy, []
    return of_policy, [
        f'{name}, test{"s" * (len(tests) > 1)} {" and ".join(tests)}: its signature before '
        f'measuring does not stand: {why}' for name, tests, why in _unsigned(project, record)]


def _unsigned(project: Any, record: DerivationRecord) -> list[tuple[str, list[str], str]]:
    """Each series whose first signature does not stand that tests the event a derivation is for:
    its name, those tests, and why."""
    life = life_of(record)
    out = []
    for name, series in project.items():
        tests = [test['name'] for test in series.tests if test['event'] == record.event] \
            if isinstance(series, TestSeries) and series.environment == life else []
        why = unsigned_first(project, series) if tests else ''
        if why:
            out.append((name, tests, why))
    return out


def _not_agreed(project: Any, params: Mapping[str, Any]) -> list[str]:
    """What a check or a prediction says while the series of the event is not signed."""
    record = project.get(params.get('derivation') or '')
    return [f'the series {name} is not signed ({why}), so nothing here is agreed'
            for name, _tests, why in (_unsigned(project, record) if isinstance(
                record, DerivationRecord) else ())]


def _is_change(project: Any, op_id: str, params: Mapping[str, Any]) -> bool:
    """Whether an operation is a change by `ACTS`. Attaching a model that is a prediction is not:
    nothing was measured."""
    return ACTS[op_id] == CHANGES and (
        op_id != ATTACH or project[params['article_model']].source != SIM)


def _agent_stands(project: Any, params: Mapping[str, Any], op_id: str) -> None:
    """Refuse an agent a tailoring that no signature stands behind, whatever its level. The first
    signature of a series is given before the article is measured, so an agent makes a change
    (`ACTS`) only of a specification a signed series holds, in whatever project it is. It may
    still check, predict and attach a model that is a prediction.
    A replay changes nothing and is not asked."""
    agent = acting.agent()
    if agent is None or being_replayed() is not None:
        return
    of_policy, of_series = _not_standing(project, params)
    if of_policy:
        raise refused(f'agent "{agent}" does not tailor under a policy whose signature does not '
                      f'stand: {of_policy}. A person '
                      f'{"confirms it with Confirm Import" if waits(_policy_of(project, params)) else "signs it"}'
                      ', or tailors the specification. Tell the person: which policy waits, and '
                      'that they do one of these',
                      'person_only')
    if of_series and _is_change(project, op_id, params):
        raise refused(f'agent "{agent}" does not tailor for an event, or attach a measured model '
                      'to it, while the first signature of a series that tests it does not stand. '
                      f'{"; ".join(of_series)}. A person signs the series before measuring '
                      '(Sign Test Series, project.sign_test_series), or tailors the specification '
                      'itself. Tell the person: which series waits, and that they do one of these',
                      'person_only')

    def base_of(name: str) -> str:
        return content_hash(project[_base(project, name)])

    record = params.get('derivation') or ''
    why, signed = not_held(project, base_of(record) if record else content_hash(
        project[params['specification']]), base_of)
    policy, change = _policy_of(project, params), _is_change(project, op_id, params)
    # a policy a person signed for something else is no word on this series
    if signed and policy is not None and policy.sha256 not in [each for _name, each in signed]:
        raise refused(f'agent "{agent}" tailors only under the policy a series was signed with: '
                      + '; '.join(f'{name} was signed with {_policy_called(project, sha256)}'
                                  for name, sha256 in signed)
                      + f', and this names {params["policy"]}. A person signs the '
                      'series with another policy, or tailors the specification. Tell the person: which '
                      'policy you would tailor under and why, and that they do one of these',
                      'person_only')
    if why and change:
        raise refused(f'agent "{agent}" does not tailor this: {why}. A person signs a series that '
                      'tests it before measuring (Sign Test Series, project.sign_test_series), or '
                      'tailors it. Tell the person: what is not signed, and that they do one of these',
                      'person_only')


def _policy_called(project: Any, sha256: str | None) -> str:
    """The policy of a signature as a person knows it: what it is called now, and its hash."""
    if sha256 is None:
        return 'no policy'
    called = next((name for name, each in project.items()
                   if isinstance(each, TailoringPolicy) and each.sha256 == sha256),
                  'a policy not in the project')
    return f'{called} ({sha256[:8]})'


def _said_not_standing(project: Any, params: Mapping[str, Any], step: Step, op_id: str) -> None:
    """Say in a step what did not stand behind it. A check or a prediction says that nothing in it
    is agreed; a person who attaches a measured model has tailored nothing yet."""
    of_policy, of_series = _not_standing(project, params)
    done = 'attached' if op_id == ATTACH else 'tailored'
    for what, key, name, why in (
            ('policy', 'no_standing_policy', params['policy'], of_policy),
            ('series', 'no_standing_series', params['specification'],
             of_series if op_id != ATTACH and _is_change(project, op_id, params) else [])):
        if why:
            said = why if isinstance(why, str) else '; '.join(why)
            step.note += f'; {done} with no standing {what}: {said}'
            step.quality = [*step.quality, {'record': name, key: why}]
    if of_series and not _is_change(project, op_id, params):
        step.note = '; '.join(filter(None, (step.note, *_not_agreed(project, params))))


def _copied(project: Any, params: Mapping[str, Any], what: str = '') -> dict[str, Any]:
    """Where a person who tailors under a policy whose signature does not stand took a value from:
    the policy, by name and hash. The value, `what` in the step's quality or a param of it, is
    that person's choice. Empty where the policy stands, or none is named."""
    policy = _policy_of(project, params)
    if policy is None or not policy.not_standing:
        return {}
    return {**({'chosen': {what: acting.person()}} if what else {}),
            'copied_from': {'name': params['policy'], 'sha256': policy.sha256,
                            'signature': f'did not stand: {policy.not_standing}'}}


def _copied_words(what: str, copied: Mapping[str, Any]) -> str:
    """`_copied` as a note says it of `what`."""
    of = copied['copied_from']
    return (f'{what}: chosen by a person, copied from {of["name"]}, a '
            'policy whose signature did not stand')


@contextmanager
def _step(project: Any, op_id: str, params: Mapping[str, Any],
          reads: Mapping[str, Sequence[str]], of: str = 'feasibility') -> Iterator[Step]:
    """`step_of`, and for an agent, where a policy allows the class `of` without a person, its
    choices recorded as its own with the policy as their basis: nobody approved the values. In
    any other class they wait for a person, as an agent's choices do."""
    _agent_stands(project, params, op_id)
    policy, agent = _policy_of(project, params), acting.agent()
    reads = {**reads, **({'policy': [params['policy']]} if policy is not None else {})}
    with step_of(project, op_id, params, 'check_issue', reads) as step:
        if policy is not None and agent is not None and policy.state(of) == 'without_person':
            step.within = choice('agent', agent, policy=(
                f'{params["policy"]}, signed by {policy.by} {policy.at}'))
        yield step
        _said_not_standing(project, params, step, op_id)


def _first_attach(steps: Sequence[Mapping[str, Any]]) -> int:
    """How many steps came before the first model was attached: the untailored ones."""
    return next((k for k, step in enumerate(steps) if step['operation'] == ATTACH), len(steps))


def _base(project: Any, name: str, steps: Sequence[Mapping[str, Any]] | None = None) -> str:
    """The specification a derivation gave before it was tailored: the last spectral density its
    untailored steps made, as it was made. `steps` are the record's own, which copies them each
    time it is asked."""
    record = project[name]
    steps = record.steps if steps is None else steps
    for step in reversed(steps[:_first_attach(steps)]):
        for entry in reversed(step['produced']):
            held = record.aliases.get(entry['name'], entry['name'])
            if held not in project:
                raise refused(f'{held}, which {name} made, is not in the project')
            if not isinstance(project[held], Psd):
                continue
            if content_hash(project[held]) != entry['sha256']:
                raise refused(f'{held} is not as {name} made it; replay the derivation, or do '
                              'its step again')
            return held
    raise refused(f'{name} has made no spectral density to tailor')


def _start(project: Any, name: str, steps: Sequence[Mapping[str, Any]] | None = None) -> str:
    """The specification notches are made in: what the last step to fill its cross terms or take
    its levels again made since the model was attached, else what was derived."""
    record = project[name]
    steps = record.steps if steps is None else steps
    for step in reversed(steps[_first_attach(steps):]):
        if step['operation'] == ATTACH:
            break
        if step['operation'] in (REFERENCE, LEVELS):
            made = step['produced'][-1]
            held = record.aliases.get(made['name'], made['name'])
            if held not in project or content_hash(project[held]) != made['sha256']:
                raise refused(f'{held} is not as {name} made it; do its step again')
            return held
    return _base(project, name, steps)


def _with_controls(project: Any, params: dict[str, Any]) -> dict[str, Any]:
    """The params with the control set the derivation chose filled in, so a replay, which has no
    derivation to ask, reads the same. Another one than it chose is refused: choosing is a step of
    its own."""
    if not params['derivation']:
        return params
    chosen = tc.carried(project[params['derivation']], 'controls') or []
    if params['controls'].strip() and set(_names_typed(params['controls'])) != set(chosen):
        raise refused(f'{params["controls"]} is not the control set of {params["derivation"]}; '
                      f'choose it first with {_op_title(CONTROLS)}', detail=of_param('controls'))
    assert isinstance(params, Resolved)
    return params.with_values({**params, 'controls': ', '.join(chosen)})


def _measured(project: Any, params: Mapping[str, Any]) -> None:
    """Refuse a refresh as the model to tailor to, as the control service refuses to load one: it
    is a check after a test, and the model that was measured stays the one to use."""
    if why := am.refresh_words(project, params['article_model']):
        raise refused(why, 'model_is_refresh', of_param('article_model'))


def _attached(project: Any, params: Mapping[str, Any], op_id: str, any_level: bool = False
              ) -> None:
    """Refuse a step of a derivation that is not a tailoring of what it derived, to the model
    attached to it, with everything in the way accepted. `any_level` lets a step read another
    level of that model than the one attached."""
    _agent_stands(project, params, op_id)
    _measured(project, params)
    name = params['derivation']
    if not name:
        return
    record = project[name]
    if record.frozen:
        return                                           # refused by the step itself
    model, level, steps = project[params['article_model']], _level(params), record.steps
    at = next((step for step in reversed(steps) if step['operation'] == ATTACH), None)
    if at is None or content_hash(model) not in [entry['sha256'] for entry in at['reads']]:
        raise refused(f'{params["article_model"]} is not the model attached to {name}; attach it '
                      'first')
    if any_level:
        level = at['quality'][0]['level']
    with core_refusals():
        read = model.level(level)
    if read != at['quality'][0]['level']:
        raise refused(f'{name} is attached to level {at["quality"][0]["level"]} of '
                      f'{params["article_model"]}; attach the level to be read')
    base = _base(project, name, steps)
    made = {entry['name'] for step in steps[_first_attach(steps):]
            for entry in step['produced']}
    if params['specification'] != base and params['specification'] not in made:
        raise refused(f'{params["specification"]} is not what {name} derived, which is {base}',
                      detail=of_param('specification'))
    waiting = _waiting(record, tl.model_findings(model, params['article_model'], project[base],
                                                 level))
    if waiting:
        raise refused(f'{name} is not tailored while this waits for a person: '
                      + '; '.join(waiting) + '. Check the model again, or a person accepts it by '
                      'that name with Accept a Finding', 'finding')


def _waiting(record: DerivationRecord | None, findings: Sequence[Any]) -> list[str]:
    """The names of these findings nobody has accepted in the record."""
    accepted = () if record is None else record.acceptances
    waiting = [name for name in (each.name for each in findings)
               if not any(accepts(held, name, ()) for held in accepted)]
    if record is not None:
        for name in waiting:
            asked_for(record, name)
    return waiting


def _policy_row(project: Any, params: Mapping[str, Any], outside: Sequence[str] = ()
                ) -> dict[str, Any]:
    """Whether what a step did is inside the policy it was done under, in words."""
    policy, name = _policy_of(project, params), params['policy']
    if policy is None:
        return v.row('Policy', 'None named, so nothing here was held to one', None, 'warn')
    if policy.not_standing:
        return v.row('Policy', f'{name}, whose signature does not stand ({policy.not_standing}), '
                     'so nothing here was held to it', None, 'warn')
    signed = f'{name}, signed by {policy.by}'
    if outside:
        return v.row('Policy', f'Outside {signed}: {"; ".join(outside)}. A person accepts that '
                     'before an issue', None, 'warn')
    return v.row('Policy', f'Inside {signed}', None, 'pass')


def _to_issue(project: Any, name: str, made: str) -> str:
    """What is next for a derivation that has made `made`: what blocks its issue, then the
    issue."""
    record = project[name]
    life = project.get(record.aliases.get(record.environment, record.environment))
    if life is None:
        return f'Bring back {record.environment}, which {name} is of: a revision is listed there'
    blocks = [each for each in open_findings(project, record, life, life.event(
        record.event_now(record.event)), made) if each.severity == 'blocks'
        and each.kind != 'agent_chose']
    said = [f'"{each.finding}": {each.action[:1].lower() + each.action[1:]}'
            + (f', or a person accepts it with {_op_title("project.accept_derivation_finding")}'
               if each.accepts else '') for each in blocks]
    return (f'A person issues {name}' if not said else
            f'{"; ".join(said)}. Then a person issues {name}')


def _said(findings: Sequence[Any]) -> list[dict]:
    return [v.row('Finding', each.name, None, 'warn') for each in findings]


# ---- what is worked out ---------------------------------------------------------------------


def _held(params: Mapping[str, Any], what: str, reads: Mapping[str, str], more: Any,
          make: Callable[[], Any]) -> Any:
    """What `make` works out from objects of these hashes, from `CACHE` when it holds it. A step
    run outside a derivation, as a replay runs one, never reads it."""
    if not params.get('derivation'):
        return make()
    key = StageCache.key({'operation': what, 'params': more, 'produced': [],
                          'reads': [{'name': name} for name in reads]}, reads)
    found = CACHE.get(key)
    if found is None:
        found = [(what, make())]
        CACHE.put(key, found)
    return found[0][1]


def _prediction(project: Any, params: Mapping[str, Any]) -> Any:
    model, spec = project[params['article_model']], project[params['specification']]
    level, controls = model.level(_level(params)), _names_typed(params['controls'])
    return _held(params, 'predict', {'specification': content_hash(spec),
                                     'article_model': content_hash(model)},
                 {'level': level, 'controls': controls},
                 lambda: tl.predict(model, tc.controlled(spec, controls), level))


def _worked_notches(project: Any, params: Mapping[str, Any]
                    ) -> tuple[Any, dict, list[tl.Notch], list[tl.Excess]]:
    model, spec = project[params['article_model']], project[params['specification']]
    predicted = _prediction(project, params)
    limits = tl.response_limits(model, predicted, _limits(params['limits']))
    notches, elsewhere = tl.propose(predicted, limits, model.resonances(_level(params)), spec)
    return predicted, limits, notches, elsewhere


def _allowed(project: Any, params: Mapping[str, Any], of: str,
             outside: Callable[[TailoringPolicy], list[str]], why: Sequence[str] = ()
             ) -> list[str]:
    """What of a change of the class `of` is outside the policy named, in words. A class the
    policy does not allow is refused to anyone; an agent is refused what is outside, and refused
    where nobody signed a policy; `why` is what else its refusal says. A replay changes nothing and is not asked."""
    policy, agent = _judging(project, params), acting.agent()
    title, asked = CLASSES[of][0], being_replayed() is None
    if policy is None:
        if agent is not None and asked:
            raise refused(f'agent "{agent}" tailors only inside a tailoring policy a person '
                          'signed; name one. Tell the person: the bounds you propose where there '
                          'is none, and that they sign them with Sign Tailoring Policy',
                          'person_only', of_param('policy'))
        return []
    if policy.state(of) == 'not_allowed' and asked:
        raise refused(f'{params["policy"]}, which {policy.by} signed, does not allow '
                      f'{title.lower()}. Tell the person: what you would do and why, and that '
                      'another policy they sign with Sign Tailoring Policy may allow it', 'person_only')
    said = outside(policy)
    if said and agent is not None and asked:
        raise refused(f'outside {params["policy"]}, which a person signed: {"; ".join(said)}. A '
                      f'person may tailor it so; agent "{agent}" may not'
                      + ''.join(f'. {each[0].upper()}{each[1:]}' for each in why)
                      + '. Tell the person: what you would do outside it and why, and that they '
                      'tailor it so or sign another policy', 'person_only')
    return said


def _ends_of(values: Any) -> list[float]:
    """The least and the most of an array; none of an empty one."""
    return [float(np.nanmin(values)), float(np.nanmax(values))] if np.size(values) else []


def _limits_not_used(project: Any, params: Mapping[str, Any]) -> list[str]:
    return tl.limits_not_used(project[params['article_model']], _prediction(project, params),
                              _limits(params['limits']))


def _outside(project: Any, params: Mapping[str, Any], notches: Sequence[tl.Notch]) -> list[str]:
    """What of these notches the policy does not allow (`_allowed`). An agent is refused too what
    would undo a person's."""
    outside = _allowed(project, params, 'notches', lambda policy: policy.refuses(notches),
                       _limits_not_used(project, params)) \
        if notches or acting.agent() is not None else []
    agent = acting.agent()
    if agent is not None and being_replayed() is None \
            and (undone := _undone(project, params, notches)):
        raise _a_persons_to_loosen(undone, agent)
    return outside


def _a_persons_to_loosen(undone: str, agent: str) -> ProtocolError:
    """The refusal of what would take from a notch or a limit a person set, whatever operation
    was to do it. `undone` says what of it, and at what frequency or gauge."""
    return refused(f'{undone}. That is for a person to loosen; agent "{agent}" may add to it or '
                   'deepen it inside the policy. Tell the person: what you want loosened and why, '
                   f'and that they do it with {_op_title(NOTCHES)} or on the specification',
                   'person_only')


def _set_by_a_person(record: DerivationRecord, step: Mapping[str, Any],
                     operation: str = NOTCHES) -> bool:
    """Whether a step is a notching a person did, approved or issued."""
    return step['operation'] == operation and (record.frozen or any(
        who['by'] == 'person' or who.get('approved_by') for who in step['chosen'].values()))


def _persons_notching(project: Any, name: str) -> tuple[DerivationRecord, Mapping[str, Any]] | None:
    """The last notching of the event a derivation is for that a person did, approved or issued,
    in any derivation of it, with the record it is in."""
    mine = project[name]
    life = mine.aliases.get(mine.environment, mine.environment)
    found = [(step['at'], k, j, record, step)
             for k, record in enumerate(project.values()) if isinstance(record, DerivationRecord)
             and record.aliases.get(record.environment, record.environment) == life
             and record.event_now(record.event) == mine.event_now(mine.event)
             for j, step in enumerate(record.steps) if _set_by_a_person(record, step)]
    return max(found, key=lambda each: each[:3])[3:] if found else None


def _undone(project: Any, params: Mapping[str, Any], notches: Sequence[tl.Notch]) -> str:
    """What these notches would take from what a person set, in words; '' for nothing: a limit
    left out or raised, or a band lowered less than theirs lowered it."""
    if not params.get('derivation'):
        return ''
    held = _persons_notching(project, params['derivation'])
    if held is None:
        return ''
    record, step = held
    theirs, mine = _limits(step['params'].get('limits', '')), _limits(params['limits'])
    for gauge, value in theirs.items():
        if gauge not in mine or mine[gauge] > value * (1.0 + tl.ROUNDING):
            return f'a person set the limit {digits(value)} at {gauge}'
    was, made = _notched_from(project, record, step)
    if was is None or made is None:
        # with either gone, how deep theirs is cannot be read, so nothing says this is as deep
        return 'a person notched the specification, and what they notched is not in the project'
    spec = project[params['specification']]
    out = tl.notched(spec, notches)
    lines = np.unique(np.concatenate([each.abscissa for each in (was, made, spec, out)]))
    one, two = tl.depth_ratio(was, made, lines), tl.depth_ratio(spec, out, lines)
    if not len(one) or not len(two):
        return ''
    with np.errstate(invalid='ignore', divide='ignore'):
        short = 10.0 * np.log10(np.nanmax(one, axis=0) / np.nanmin(two, axis=0))
    short = np.where(np.isfinite(short), short, 0.0)
    at = int(np.argmax(short))
    return ('' if short[at] <= tl.SAME_DB else
            f'a person lowered the specification at {hertz(lines[at])} by {short[at]:.2f} dB more')


def _notched_from(project: Any, record: DerivationRecord, step: Mapping[str, Any]
                  ) -> tuple[Psd | None, Psd | None]:
    """The specification a notching read and the one it made, each as it is now; None for one the
    project does not have."""
    held = (next((project.get(record.aliases.get(entry['name'], entry['name']))
                  for entry in step[key] if entry.get('param', 'specification')
                  == 'specification'), None) for key in ('reads', 'produced'))
    was, made = (each if isinstance(each, Psd) else None for each in held)
    return was, made


def _notched_by_a_person(project: Any, sha256: str, operation: str = NOTCHES
                         ) -> tuple[DerivationRecord, Mapping[str, Any]] | None:
    """The last notching of a person's that the object of this content comes of, by the steps of
    every derivation, with the record it is in. None for one that comes of none."""
    records = [each for each in project.values() if isinstance(each, DerivationRecord)]
    steps = [(record, step) for record in records for step in record.steps]
    of, found = {sha256}, []
    grew = True
    while grew:
        grew = False
        for record, step in steps:
            if not of & {entry['sha256'] for entry in step['produced']}:
                continue
            if _set_by_a_person(record, step, operation):
                if not any(step is each for _record, each in found):
                    found.append((record, step))
                continue                                # what it was notched from is not notched
            new = {entry['sha256'] for entry in step['reads']} - of
            of |= new
            grew = grew or bool(new)
    return max(found, key=lambda each: each[1]['at']) if found else None


def keeps_notches(project: Any, op_id: str, names: Sequence[str]
                  ) -> Callable[[Sequence[str]], None]:
    """Asked before a step that reads the objects `names`: what to call with the names of what it
    made, which refuses an agent a specification that takes from a notch or a limit a person set.

    Any operation a derivation records is asked (`ops_environment.step_of`), since a level a
    person lowered can be raised by typing it, by a margin or by a fit as well as by a notch. The
    steps of a tailoring ask for themselves (`_outside`), with the notches they are about to make.
    What a person set and has since loosened is held to where they left it."""
    agent = acting.agent()
    if agent is None or being_replayed() is not None or op_id in (*STEPS, *BESIDE):
        return lambda _made: None
    held = []
    for name in dict.fromkeys(names):
        if not isinstance(of := project.get(name), (Psd, *_SINES)):
            continue
        notching = _notched_by_a_person(project, content_hash(of),
                                        NOTCHES if isinstance(of, Psd) else SINE_NOTCH)
        if notching is not None:
            # as it stands now: an edit in place writes over it
            held.append((*notching, copy.deepcopy(project[name])))

    def made(products: Sequence[str]) -> None:
        for record, step, before in held:
            for name in products:
                out = project.get(name)
                if isinstance(before, Psd):
                    undone = _raised(project, record, step, before, out) \
                        if isinstance(out, Psd) else ''
                else:
                    undone = _sine_raised(step, before, out) if isinstance(out, _SINES) else ''
                if undone:
                    raise _a_persons_to_loosen(undone, agent)
    return made


_SINES = (SineLevel, SineSweepSpecification)


def _sine_raised(step: Mapping[str, Any], before: Any, out: Any) -> str:
    """What a swept sine level `out`, made from `before`, takes from a notch of a person's, in
    words. The step that notched it says over which bands."""
    was, now = (sn.curves_of(each, 'It') for each in (before, out))
    lines = np.unique(np.concatenate([each.frequency for each in (*was, *now)]))
    lines = lines[np.any([(lines >= notch['low_hz']) & (lines <= notch['high_hz'])
                          for entry in step['quality'] for notch in entry.get('notches', ())],
                         axis=0)]
    low, high = (pick(end(each.frequency) for each in (*was, *now))
                 for pick, end in ((max, np.min), (min, np.max)))
    lines = lines[(lines >= low) & (lines <= high)]
    if not len(lines):
        return ''
    then, after_ = (np.max([sn.between(lines, each.frequency, each.level) for each in curves],
                           axis=0) for curves in (was, now))
    up = 20.0 * np.log10(after_ / then)
    at = int(np.argmax(up))
    return ('' if up[at] <= tl.SAME_DB else
            f'a person notched the profile at {hertz(lines[at])}, and this raises it there '
            f'by {up[at]:.2f} dB')


def _raised(project: Any, record: DerivationRecord, step: Mapping[str, Any], before: Psd,
            out: Psd) -> str:
    """What `out`, made from `before`, takes from a notching of a person's, in words: a gauge
    taken further over a limit they set, or a level raised where they lowered it."""
    limits = _limits(step['params'].get('limits', ''))
    model = next((project.get(record.aliases.get(entry['name'], entry['name']))
                  for entry in step['reads'] if entry.get('param') == 'article_model'), None)
    if limits and isinstance(model, ArticleModel):
        then, now = (_over_limits(model, step['params'], limits, each) for each in (before, out))
        for gauge, value in limits.items():
            if now.get(gauge, 0.0) > max(then.get(gauge, 0.0), 1.0) * 10.0 ** (tl.SAME_DB / 10.0):
                return (f'a person set the limit {digits(value)} at {gauge}, and this takes the '
                        f'response there {10.0 * np.log10(now[gauge]):.2f} dB over it')
    was, theirs = _notched_from(project, record, step)
    lines = np.unique(np.concatenate([each.abscissa for each in (was, theirs, before, out)
                                      if each is not None]))
    raised = tl.depth_ratio(out, before, lines)
    if not len(raised):
        return 'a person notched the specification, and this has none of its channels to compare'
    # where they lowered it, by what they made or by what it is now; everywhere, where what they
    # notched is gone and nothing says where that was
    lowered = np.ones(len(lines), dtype=bool) if was is None else np.zeros(len(lines), dtype=bool)
    least = 10.0 ** (tl.SAME_DB / 10.0)
    with np.errstate(invalid='ignore', divide='ignore'):
        for each in (theirs, before) if was is not None else ():
            ratio = np.empty((0,)) if each is None else tl.depth_ratio(was, each, lines)
            if len(ratio):
                lowered |= np.any(ratio > least, axis=0)
        up = 10.0 * np.log10(np.max(np.where(np.isfinite(raised), raised, 1.0), axis=0))
    up = np.where(lowered, up, 0.0)
    at = int(np.argmax(up))
    return ('' if up[at] <= tl.SAME_DB else
            f'a person lowered the specification at {hertz(lines[at])}, and this raises it there '
            f'by {up[at]:.2f} dB')


def _over_limits(model: ArticleModel, params: Mapping[str, Any], limits: Mapping[str, float],
                 spec: Psd) -> dict[str, float]:
    """{gauge: the most its response to `spec` is of its limit, as a ratio of densities}; empty
    where the model predicts none, and the levels alone are then compared."""
    try:
        predicted = tl.predict(model, tc.controlled(spec, _names_typed(params.get('controls', ''))),
                               model.level(_level({'level': -1, **params})))
        held = tl.response_limits(model, predicted, limits)
    except ValueError:
        return {}
    with np.errstate(invalid='ignore', divide='ignore'):
        over = {predicted.rows[row]: predicted.asd[:, row] / values
                for row, (values, _whose) in held.items()}
    return {gauge: float(np.max(each[np.isfinite(each)], initial=0.0))
            for gauge, each in over.items()}


# ---- the model ------------------------------------------------------------------------------


def _model_said(name: str, model: ArticleModel) -> str:
    """A model by the article it is of and, where that is another name, its own. Which content it
    had is recorded with what the step read."""
    article = model.header['identity']['design']['name']
    return article if article == name else f'{article} ({name})'


#: before a figure that is known only to be no less
_AT_LEAST = {False: '', True: 'at least '}


def _model_reading(name: str, model: ArticleModel, later: Sequence[str] = (),
                   level: int | None = None) -> dict[str, Any]:
    low, high = model.valid_band
    rows = [v.row('Article', model.header['identity']['design']['name'], None, 'info'),
            v.row('Model', name, None, 'info'),
            v.row('Values', label_words(model.source), None, 'info'),
            v.row('Last check', model.last_check.describe(), None,
                  'pass' if model.last_check.current else 'warn'),
            *([v.row('Closing check', closing, None, 'warn')]
              if (closing := tl.closing_said(model)) else []),
            *(v.row('Abrupt step', said, None, 'warn') for said in tl.abrupt_said(model, level)),
            v.row('Valid', str(low_to_high(digits(low), digits(high))), 'Hz', 'info')]
    rows += _brought_rows(model)
    if model.imported_by is not None:
        rows.append(v.row('Imported by', _who(model.imported_by), None, 'info'))
    if model.parent:
        rows.append(v.row('Refresh of' if model.is_refresh else 'Replaces', model.parent, None,
                          'info'))
    if later:
        rows.append(v.row('Superseded by', ', '.join(later), None, 'warn'))
    rows += [v.row(f'Level {k}', (f'{db:.2f} dB' if db is not None else 'not stated')
                   + f', {_AT_LEAST[model.levels[k]["time_basis"] != "measured"]}{lasting(seconds)} '
                   'on the article'
                   + (', the one read' if k == model.highest_level else ''), None, 'info')
             for k, seconds, db in model.exposure()]
    rows.append(v.row('Response limits held', '; '.join(_limits_held(model)) or 'None', None,
                      'info'))
    rows.append(v.row('Level means', model.header['level_reference']['description'], None, 'info'))
    return v.reading(name, rows)


def _limits_held(model: ArticleModel) -> list[str]:
    """Each response limit in force when the article was measured, in words."""
    of = {row['channel']: row for row in model.gauges}
    out = []
    for each in model.header.get('limits', {}).get('response', ()):
        row = of.get(each['channel'])
        if row is None:
            continue
        density = each['statistic'] == 'psd'
        unit = typed_units.per_hertz(row['units']) if density else row['units']
        out.append(f'{am.dof_of(row) if "node" in row else row["label"]}, '
                   f'{"density" if density else each["statistic"].replace("band_", "")}: '
                   + (f'{digits(float(each["value"]))} {unit}' if 'value' in each else
                      f'a spectrum, {unit}'))
    return out


#: what each figure of a station limit is, in words, and its unit
_FIGURE_WORDS = {
    'voltage_peak_v': ('drive peak', 'V'), 'voltage_rms_v': ('drive rms', 'V'),
    'force_random_rms_n': ('random force rms', 'N'), 'force_sine_peak_n': ('sine force peak', 'N'),
    'force_shock_peak_n': ('shock force peak', 'N'),
    'velocity_peak_m_per_s': ('velocity peak', 'm/s'),
    'stroke_peak_to_peak_m': ('stroke, peak to peak', 'm'), 'moving_mass_kg': ('moving mass', 'kg')}


def _model_views(name: str, model: ArticleModel) -> list[dict]:
    limited = {row['channel']: row for row in model.station_limits}
    return [_model_reading(name, model),
            v.table('Channels', ('Channel', 'Label', 'Role', 'At', 'Unit', 'Station limits'),
                    [[str(row['channel']), row['label'], row['role'],
                      am.dof_of(row) if 'node' in row else '', row['units'],
                      ', '.join(f'{_FIGURE_WORDS[key][0]} {digits(limited[row["channel"]][key])} '
                                f'{_FIGURE_WORDS[key][1]}' for key in am.STATION_FIGURES
                                if key in limited.get(row['channel'], {}))]
                     for row in model.channels]),
            v.table('Resonances', ('Mode', 'Frequency [Hz]', 'Damping'),
                    [[str(each.mode), digits(each.frequency), digits(each.damping)]
                     for each in model.resonances()])]


def _checks_from_a_person() -> None:
    """Refuse an agent's ledger: its last verdict is what a tailoring goes ahead on, so taking one
    is as good as accepting that the model is current."""
    agent = acting.agent()
    if agent is not None:
        raise refused(f'the checks of a model are taken by a person; agent "{agent}" may not, '
                      'since they say whether it is still to be tailored to', 'person_only')


def import_article_model(project: Any, params: Resolved) -> list[dict]:
    """`project.import_article_model`: a model's folder, and its check ledger, into the project."""
    if not params['path'].strip():
        raise bad_request('an article model is read from its folder', of_param('path'))
    if params['ledger_path'].strip():
        _checks_from_a_person()
    with core_refusals():
        model = am.read(params['path'].strip(), params['ledger_path'].strip() or None)
        name = project.add(project._unique(params['name'].strip()
                                           or model.header['identity']['design']['name']), model)
    bring_in.marked(project, [name], params['path'].strip())
    model.imported_by = chosen_by(['path'], params.given)['path']
    return _model_views(name, model)


def set_model_ledger(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.set_model_ledger`: a longer check ledger of a model the project holds, and the
    open derivations that rested on an earlier check."""
    _checks_from_a_person()
    name = params['article_model']
    if not params['path'].strip():
        raise bad_request('a check ledger is read from its file', of_param('path'))
    with core_refusals():
        ledger = am.read_ledger(params['path'].strip())
    _edited(project, name, 'set_ledger', ledger)
    model = project[name]
    rows = []
    for held, record in project.items():
        if not isinstance(record, DerivationRecord):
            continue
        for step in record.steps:
            said = next((each for each in step.get('quality', ())
                         if each.get('model_hash') == model.model_hash), None)
            if step['operation'] == ATTACH and said and said['check'] != model.last_check.seq:
                rows.append([held, record.revision or 'Open', str(said['check'] or 'None'),
                             model.last_check.describe(),
                             'Nothing: it was issued on the check it read' if record.frozen else
                             f'Do {_op_title(ATTACH)} again for it, which reads this check'])
    view = _model_reading(name, model)
    waiting = [row[0] for row in rows if row[1] == 'Open']
    if waiting:
        view['rows'].insert(0, v.row('Next', f'{", ".join(waiting)} still rests on an earlier '
                                     f'check: do {_op_title(ATTACH)} again for each', None, 'warn'))
    return [view,
            v.table('Derivations that rest on another check',
                    ('Derivation', 'Revision', 'Check read', 'Last check', 'What to do'), rows)]


def attach_article_model(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.attach_article_model`: name the model a derivation is tailored to, by its hash,
    the level read and the last check, and say what stands in the way."""
    name, spec, level = params['article_model'], params['specification'], _level(params)
    _measured(project, params)
    model = project[name]
    if params['derivation'] and not project[params['derivation']].frozen:
        base = _base(project, params['derivation'])
        if spec != base:
            raise refused(f'{spec} is not what {params["derivation"]} derived, which is {base}',
                          detail=of_param('specification'))
    with _step(project, ATTACH, params, {'article_model': [name], 'specification': [spec]}) as step, \
            core_refusals():
        level = model.level(level)
        findings = tl.model_findings(model, name, project[spec], level)
        low = '' if [f for f in findings if f.kind == 'model_band'] else tl.low_coherence(
            model, level, project[spec])
        check, above = model.last_check, tl.above_said(model, project[spec], level)
        (held,) = tl.as_quality(name, findings, [
            *([low] if low else []), *tl.rests_on(model, project[spec], level)]) or [{'record': name}]
        step.quality = [{**held, 'model_hash': model.model_hash, 'level': level,
                         'check': check.seq, 'verdict': check.verdict}]
        step.note = (f'{_model_said(name, model)}, level '
                     f'{level}, {check.describe()}')
        if closing := tl.closing_said(model).split('. ')[0].rstrip('.'):
            step.note += f'; {closing[:1].lower()}{closing[1:]}'
    view = _model_reading(name, model, am.refreshed_as(project, model.model_hash), level)
    view['rows'] += [*_said(findings), *v.notes([low]), *v.notes([above], 'warn')]
    if model.source == SIM:
        view['rows'] += v.notes(_not_agreed(project, params), 'warn')
    return [view]


# ---- what tailoring does --------------------------------------------------------------------


def tailor_notches(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_notches`: a copy of the specification, lowered at the article's resonances
    where a gauge would be over its limit."""
    model_name, name = params['article_model'], params['specification']
    _attached(project, params, NOTCHES)
    params = _with_controls(project, params)
    record = params['derivation']
    if record and not project[record].frozen and name != (start := _start(project, record)):
        raise refused(f'notches are made in {start}, and never in one already notched')
    with _step(project, NOTCHES, params,
               {'article_model': [model_name], 'specification': [name]}, 'notches') as step, \
            core_refusals():
        spec, model = project[name], project[model_name]
        predicted, limits, notches, elsewhere = _worked_notches(project, params)
        policy = _policy_of(project, params)
        channels, enforced = tc.limit_channels(
            [] if policy is None else policy.classes['notches']['bands'], model,
            predicted.frequency, {predicted.rows[row]: held for row, held in limits.items()},
            notches)
        copied = _copied(project, params, 'limit_channels') if channels else {}
        if copied:
            enforced = [each.replace('the policy names', 'a person names') for each in enforced]
            enforced.append(_copied_words(
                f'limit channels {", ".join(each["dof"] for each in channels)}', copied))
        outside = _outside(project, params, notches)
        out = tl.notched(spec, notches)
        tl.check_not_raised(spec, out)
        tailored = (f'Tailored to {_model_said(model_name, model)}, level '
                    f'{model.level(_level(params))}')
        out.comment = ['; '.join(each for each in (said, tailored) if each)
                       for said in out.comment]
        added = project._derive(name, out, project._unique(params['name'].strip()
                                                           or after(name, 'Tailored')),
                                others=[model_name])
        step.produced = [added]
        findings = tl.elsewhere_findings(elsewhere, model_name)
        if outside:
            findings.append(tl.policy_finding(outside, params['policy'], notches=[
                [each.start, each.stop, each.depth_db, each.octaves] for each in notches]))
        step.quality = [entry for record_name in (model_name, params['policy'])
                        for entry in tl.as_quality(record_name, [
                            each for each in findings if each.record_name == record_name])]
        if channels:
            step.quality.append({'record': name if copied else params['policy'],
                                 'limit_channels': channels, **copied})
        why = ([each.describe() for each in notches] or
               ['no gauge is over its limit at a resonance, so nothing was lowered'] if limits
               else ['no gauge has a spectral limit, so no notch was looked for'])
        why += [*_limits_not_used(project, params), *enforced]
        step.note = '; '.join(why)
    rows = [v.row('Made', added, None, 'info'), _policy_row(project, params, outside),
            *v.notes(why), *_said(findings),
            *v.notes(tl.rests_on(model, spec, _level(params)), 'warn')]
    lines = [v.series(label, role, np.asarray(data.abscissa),
                      np.abs(np.asarray(data.ordinate)[0]))
             for label, role, data in ((name, 'other', spec), (added, 'reference', out))]
    unit = unit_text(str(spec.ordinate_dim[0]))
    return [v.spectrum(f'{spec.response_dof[0]}, before and after',
                       v.axis('Frequency', 'Hz', 'log'), v.axis('PSD', unit, 'log'), lines,
                       regions=[v.region(each.start, each.stop, 'cut',
                                         f'{each.depth_db:.2f} dB') for each in notches]),
            v.reading('Notches', rows),
            v.table('Notches', ('From [Hz]', 'To [Hz]', 'Depth [dB]', 'Width [octaves]', 'Modes',
                                'Set by'),
                    [[digits(each.start), digits(each.stop), f'{each.depth_db:.2f}',
                      f'{each.octaves:.3f}', ', '.join(map(str, each.modes)), each.gauge]
                     for each in notches])]


def _density_table(project: Any, params: Mapping[str, Any], predicted: Any) -> list[dict]:
    """The predicted density at each gauge with a spectral limit, where it is nearest its limit:
    the limits the model holds and those the derivation was last notched to. The rms beside it is
    held to none of them."""
    record = project.get(params['derivation']) if params['derivation'] else None
    typed = '' if record is None else next(
        (step['params'].get('limits', '') for step in reversed(record.steps)
         if step['operation'] == NOTCHES), '')
    model = project[params['article_model']]
    limits = tl.response_limits(model, predicted, _limits(typed))
    if not limits:
        return []
    placed, rows = [model.gauges[k] for k in model.placed()], []
    for row, (_limit, whose) in limits.items():
        for each in tc.shares_of_limits(predicted, {row: (_limit, whose)}):
            unit = placed[row]['units']
            scale = si_factor(unit) ** 2
            rows.append([each.channel, each.what.removeprefix('Response at ').removesuffix(' Hz'),
                         digits(each.asked / scale), digits(each.limit / scale),
                         typed_units.per_hertz(unit), f'{each.share:.0%}', whose])
    return [v.table('Density at the gauges, against their density limits', (
        'Channel', 'Nearest its limit at [Hz]', 'Predicted', 'Limit', 'Unit', 'Share', 'Limit from'),
        rows)]


def _asked_table(title: str, asked: Sequence[tl.Asked], none: str = 'Not known'
                 ) -> dict[str, Any]:
    return v.table(title, ('Quantity', 'Channel', 'Predicted', 'Limit', 'Unit', 'Share', 'Rms',
                           'Peak', 'Peak over rms'),
                   [[each.what, each.channel, digits(each.asked),
                     'Not known' if each.limit is None else digits(each.limit), each.unit,
                     '' if each.share is None else f'{each.share:.0%}',
                     '' if each.rms is None else digits(each.rms),
                     '' if each.peak is None else digits(each.peak),
                     '' if not each.rms or each.peak is None else f'{each.peak / each.rms:.2f}']
                    for each in asked])


def _station(model: ArticleModel, name: str, predicted: Any
             ) -> tuple[list[tl.Asked], list[Any], list[str]]:
    """What is asked of the station by the limits the model holds, the findings, and the notes.
    The peaks are read as `project.check_feasibility` reads them; the rms limits, which
    `from_drives` does not read, are held here."""
    asked, notes, rated = tl.station_asks(model, predicted)
    rms = [each for each in asked if each.what.endswith('rms')]
    judged = replace(rated, demands=[each for each in rated.demands if each.kind != 'force'])
    return asked, [*tl.over_findings(rms, name), *from_drives(judged)], notes


def _over_share(project: Any, params: Mapping[str, Any], share: str, asked: Sequence[tl.Asked]
                ) -> list[Any]:
    """The finding where more is predicted than the share of a limit the policy allows; none
    without a policy that stands. It waits for a person, whoever tailored."""
    policy = _judging(project, params)
    if policy is None:
        return []
    most = policy.classes['feasibility'][share]
    past = [each for each in asked
            if each.share is not None and each.share > most * (1.0 + tl.ROUNDING)]
    over = [f'{each.what.lower()} at {each.channel} is {each.share:.0%} of its limit, and the '
            f'policy allows {most:.0%}' for each in past]
    return [tl.policy_finding(over, params['policy'], most=most, shares=[
        [each.channel, each.share] for each in past])] if over else []


def _by_record(findings: Sequence[Any], notes: Sequence[str], first: str) -> list[dict[str, Any]]:
    """The findings with `first`, and the notes, but what is outside a policy with the policy."""
    policy = dict.fromkeys(each.record_name for each in findings if each.kind == 'outside_policy')
    return [*tl.as_quality(first, [each for each in findings if each.kind != 'outside_policy'],
                           notes),
            *(entry for name in policy for entry in tl.as_quality(name, [
                each for each in findings if each.kind == 'outside_policy']))]


def tailor_controls(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_controls`: which of the specification's gauges the test is controlled at.
    The specification keeps every level it has, and the control law is named with the test."""
    model_name, name = params['article_model'], params['specification']
    _attached(project, params, CONTROLS)
    policy, chosen = _policy_of(project, params), _names_typed(params['controls'])
    copied = {} if chosen else _copied(project, params)
    if copied and policy is not None:
        # a value of the step like one the person typed, so the step holds it without the policy
        named = policy.classes['feasibility']['gauges']
        chosen = [each for each in tc.controls_of(project[params['specification']])
                  if each in named]
        params = Resolved({**params, 'controls': ', '.join(chosen)},
                          {*getattr(params, 'given', ()), 'controls'})
    with _step(project, CONTROLS, params,
               {'article_model': [model_name], 'specification': [name]}) as step, core_refusals():
        spec, model, level = project[name], project[model_name], _level(params)
        named = [] if policy is None else policy.classes['feasibility']['gauges']
        chosen = chosen or [each for each in tc.controls_of(spec) if each in named]
        if not chosen:
            raise Needs('name the gauges to control at: no policy names one the '
                        'specification has a level at', 'controls')
        part = tc.controlled(spec, chosen)
        chosen = tc.controls_of(part)
        outside = _allowed(project, params, 'feasibility', lambda held: [
            f'{each} is not a gauge the policy names for control' for each in chosen
            if each not in held.classes['feasibility']['gauges']])
        size = tc.condition_of(model, chosen, tl.written_band(spec), level)
        findings = [tl.policy_finding(
            outside, params['policy'], gauges=chosen)] if outside else []
        step.quality = [{'record': name, 'controls': chosen,
                         'condition': size if np.isfinite(size) else None, **copied},
                        *_by_record(findings, [], params['policy'])]
        step.note = (f'controlled at {", ".join(chosen)}, of {", ".join(tc.controls_of(spec))}; '
                     f'the largest condition number is {size:.3g}')
        if copied:
            step.note += '; ' + _copied_words(f'gauges {", ".join(chosen)}', copied)
    return [v.reading('Control Set', [
        v.row('Controls', ', '.join(chosen), None, 'info'),
        v.row('Condition number, largest', f'{size:.3g}', None, 'info'),
        v.row('Control law', 'As the test names it', None, 'info'),
        _policy_row(project, params, outside), *_said(findings)])]


def _from_derived(project: Any, params: Mapping[str, Any]) -> None:
    """Refuse to fill or reshape anything but what the derivation gave before it was tailored."""
    name = params['derivation']
    if name and not project[name].frozen and params['specification'] != (
            base := _base(project, name)):
        raise refused(f'this is done to what {name} derived before it was tailored, {base}, and '
                      f'not to {params["specification"]}. To do it to that, start another '
                      'derivation of the event and make it there before the model is attached',
                      detail=of_param('specification'))


def _drawn(name: str, spec: Psd, cross: str) -> list[dict]:
    """The levels of a reference, and the coherence and phase of its pairs as `cross` gave them."""
    names, held = tc.controls_of(spec), {}
    for row in range(spec.num_records):
        held[str(spec.response_dof[row]), str(spec.reference_dof[row])] = row
    values = np.asarray(spec.ordinate, dtype=complex)
    zero = np.zeros(values.shape[1], dtype=complex)
    matrix = np.array([[values[held[a, b]] if (a, b) in held else zero for b in names]
                       for a in names]).transpose(2, 0, 1)
    units = ['g' if str(spec.ordinate_dim[held[each, each]]) == 'acceleration**2/frequency' else ''
             for each in names]
    scale = np.array([si_factor(unit) if unit else 1.0 for unit in units])
    return matrix_views(name, ReferenceMatrix(
        np.asarray(spec.abscissa, dtype=float), matrix / scale[:, None] / scale[None, :],
        tuple(names), tuple(units), 'levels', CROSS_NONE if cross == 'none' else tc.CROSS[cross],
        {}))


def tailor_reference(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_reference`: the specification on the model's lines, with the cross terms it
    left open."""
    model_name, name = params['article_model'], params['specification']
    # a buzz test is a low-level run, and the model is attached at the level the test is judged at
    _attached(project, params, REFERENCE, any_level=params['cross'] == 'buzz_test')
    _from_derived(project, params)
    params = _with_controls(project, params)
    with _step(project, REFERENCE, params, {'article_model': [model_name], 'specification': [name]},
               'reference') as step, core_refusals():
        spec, model = project[name], project[model_name]
        found: list[dict[str, Any]] = []
        out, lines, coherence, phase, notes = tc.fill_cross_terms(
            model, spec, params['cross'], _level(params), _names_typed(params['controls']), found)
        outside = _allowed(project, params, 'reference',
                           lambda held: held.refuses_cross_terms(lines, coherence, phase))
        added = project._derive(name, out, project._unique(params['name'].strip()
                                                           or after(name, 'Reference')),
                                others=[model_name])
        step.produced = [added]
        findings = [tl.policy_finding(
            outside, params['policy'], coherence=_ends_of(coherence),
            phase_deg=_ends_of(phase))] if outside else []
        findings += [_of_core(each, model_name) for each in found]
        step.quality = _by_record(findings, notes, model_name)
        read, estimate = '', {}
        if params['cross'] != 'none':
            at = tc.level_read(model, params['cross'], _level(params))
            read = f', read at level {at} of the model'
            if params['cross'] != 'measured':
                estimate = drive_estimate(params['cross'], (
                    f'the FRFs of the article model {model_name} at level {at}'), model_name)
            if _level(params) is None:
                read += f', its {"lowest" if params["cross"] == "buzz_test" else "highest"}'
        step.quality.append({'record': name, 'cross_terms': tc.CROSS[params['cross']], **estimate})
        step.note = (f'cross terms: {tc.CROSS[params["cross"]]}{read}, on '
                     f'{count_of(len(out.abscissa), "line")}; every level is as it was')
    return [v.reading('Reference', [v.row('Made', added, None, 'info'),
                                    _policy_row(project, params, outside), *v.notes([step.note]),
                                    *_estimate_rows(estimate), *_said(findings),
                                    *v.notes(notes)]), *_drawn(added, out, params['cross'])]


def tailor_levels(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_levels`: the derivation run again with the field taken to the control
    through the model, so that the gauges the policy names have their field response. An agent
    prepares it and a person approves it with the issue."""
    model_name, name = params['article_model'], params['specification']
    _attached(project, params, LEVELS)
    _from_derived(project, params)
    policy, replaying = _policy_of(project, params), being_replayed()
    if policy is None:
        raise refused('the levels are taken again only by a policy, which names the gauges to be '
                      'matched and how far a level may move', 'person_only'
                      if acting.agent() is not None else 'refused', of_param('policy'))
    _allowed(project, params, 'reshape', lambda _held: [])
    record = project[params['derivation']] if params['derivation'] else (
        None if replaying is None else replaying.record)
    if record is None:
        raise refused('the levels are taken again inside a derivation, whose steps are run again',
                      detail=of_param('derivation'))
    if record.frozen and params['derivation']:
        raise refused(f'{params["derivation"]} was issued and takes no more steps; tailor it first')
    inputs = [record.aliases.get(each, each) if params['derivation'] else each
              for each in _sources_of(record)]
    if gone := [each for each in inputs if each not in project]:
        raise refused(f'the levels are taken again from what the derivation read, and the project '
                      f'does not have {", ".join(gone)} any more: bring it back under that name')
    if replaying is None and params['sources'].strip() \
            and set(_names_typed(params['sources'])) != set(inputs):
        raise refused(f'the levels are taken again from what {params["derivation"]} read, which is '
                      f'{", ".join(inputs)}: leave Read from blank, or name those',
                      detail=of_param('sources'))
    params = params.with_values({**params, 'sources': '\n'.join(inputs)}) \
        if isinstance(params, Resolved) else {**params, 'sources': '\n'.join(inputs)}
    with _step(project, LEVELS, params, {'article_model': [model_name], 'specification': [name],
                                         'sources': inputs}, 'reshape') as step, core_refusals():
        spec, model, level = project[name], project[model_name], _level(params)
        gauges, controls = policy.classes['reshape']['gauges'], tc.controls_of(spec)
        if not gauges:
            raise ValueError(f'{params["policy"]} names no gauge to be matched')
        if len(controls) != 1 or spec.num_records != 1:
            raise ValueError('the levels are taken again for a specification of one control')
        product = next(old for old in _recorded_names(record, name))
        again, mapped = run_through(project, record, product, tc.field_mapped(
            model, gauges, controls[0], spec.known_dim(0), level))
        if not mapped:
            raise ValueError(f'nothing the derivation combined has a record at '
                             f'{", ".join(gauges)}, so there is no response to match')
        out = tc.reshaped(spec, again, model.valid_band)
        lines, moved = tc.change_db(spec, out)
        outside = _allowed(project, params, 'reshape',
                           lambda held: held.refuses_change(lines, moved))
        out.comment = [(f'Levels taken from the response at {", ".join(gauges)} through '
                       f'{_model_said(model_name, model)}, level {model.level(level)}')]
        added = project._derive(name, out, project._unique(params['name'].strip()
                                                           or after(name, 'Reshaped')),
                                others=[model_name])
        step.produced = [added]
        findings = [tl.policy_finding(
            outside, params['policy'], change_db=_ends_of(moved))] if outside else []
        copied = _copied(project, params, 'matched')
        step.quality = [{'record': name, 'up_db': float(max(moved.max(), 0.0)),
                         'down_db': float(max(-moved.min(), 0.0)), 'matched': list(gauges),
                         **copied},
                        *_by_record(findings, [], params['policy'])]
        step.note = (f'the derivation run again with {", ".join(mapped)} taken to {controls[0]} '
                     f'through the model, to match {", ".join(gauges)}: up {max(moved.max(), 0):.2f} '
                     f'dB and down {max(-moved.min(), 0):.2f} dB at most; its margin, duration '
                     'and statistics are as they were')
        if copied:
            step.note += '; ' + _copied_words(f'gauges {", ".join(gauges)}', copied)
    unit = unit_text(str(spec.ordinate_dim[0]))
    return [v.spectrum(f'{controls[0]}, before and after', v.axis('Frequency', 'Hz', 'log'),
                       v.axis('PSD', unit, 'log'),
                       [v.series(label, role, np.asarray(data.abscissa),
                                 np.abs(np.asarray(data.ordinate)[0]))
                        for label, role, data in ((name, 'other', spec),
                                                  (added, 'reference', out))]),
            v.reading('Levels', [v.row('Made', added, None, 'info'),
                                 _policy_row(project, params, outside), *v.notes([step.note]),
                                 *_said(findings)])]


def _sources_of(record: DerivationRecord) -> list[str]:
    """What the untailored steps of a derivation start from, by the names it recorded."""
    steps, made, out = record.steps, set(), {}
    for step in steps[:_first_attach(steps)]:
        out.update(dict.fromkeys(entry['name'] for entry in step['reads']
                                 if entry['name'] not in made))
        made.update(entry['name'] for entry in step['produced'])
    return list(out)


def _recorded_names(record: DerivationRecord, name: str) -> list[str]:
    """The names a record has for an object, the name it goes by now last."""
    return [*(old for old, new in record.aliases.items() if new == name), name]


def tailor_feasibility(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_feasibility`: the drives a specification takes on the article against what
    the station can give."""
    model_name, name = params['article_model'], params['specification']
    _attached(project, params, FEASIBILITY)
    params = _with_controls(project, params)
    with _step(project, FEASIBILITY, params,
               {'article_model': [model_name], 'specification': [name]}) as step, core_refusals():
        predicted = _prediction(project, params).with_ratings(duration=params['duration_s'])
        asked, findings, notes = _station(project[model_name], model_name, predicted)
        shares = [each for each in asked if each.share is not None]
        over = _over_share(project, params, 'drive_share', shares)
        findings = [*findings, *over]
        step.quality = [*_by_record(findings, notes, model_name),
                        {'record': name, PEAKS_OVER: params['duration_s']}]
        most = max(shares, key=lambda each: each.share or 0.0, default=None)
        step.note = ('no station limit could be held against it' if most is None else
                     f'the most asked for is {most.what.lower()} at {most.channel}, '
                     f'{most.share:.0%} of its limit')
    return [v.reading('Station', [v.row('Result', step.note, None, 'warn' if findings else 'info'),
                                  _policy_row(project, params, [each.effect.rstrip('.')
                                                                for each in over]),
                                  *_said(findings),
                                  *v.notes([*notes, compared_as(params['duration_s']), *lasts_otherwise(
                                      project, name, params['duration_s'], params['derivation'])]),
                                  *v.notes(_not_agreed(project, params), 'warn')]),
            _asked_table(f'Asked of the station, peaks over '
                         f'{lasting(params["duration_s"])}', asked)]


def tailor_response(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_response`: the response predicted at every gauge, as spectral densities
    marked as a prediction."""
    model_name, name = params['article_model'], params['specification']
    _attached(project, params, RESPONSE)
    params = _with_controls(project, params)
    with _step(project, RESPONSE, params,
               {'article_model': [model_name], 'specification': [name]}) as step, core_refusals():
        model = project[model_name]
        predicted = _prediction(project, params)
        out = tl.predicted_response(predicted, f'{project[name].num_records} records of a '
                                    f'specification through {_model_said(model_name, model)}')
        added = project._derive(name, out, project._unique(
            params['name'].strip() or after(name, 'Predicted Response')), others=[model_name])
        gauges = tl.gauge_rms(model, predicted)
        findings = tl.over_findings(gauges, model_name)
        step.produced = [added]
        over = _over_share(project, params, 'response_share', [
            *(each for each in gauges if each.share is not None),
            *tc.shares_of_limits(predicted, tl.response_limits(model, predicted))])
        findings += over
        step.quality = _by_record(findings, predicted.notes, model_name)
        step.note = 'the response predicted at every gauge'
    return [v.reading('Predicted Response', [v.row('Made', added, None, 'info'),
                                             _policy_row(project, params, [
                                                 each.effect.rstrip('.') for each in over]),
                                             *_said(findings),
                                             *v.notes(predicted.notes),
                                             *v.notes([tl.above_said(
                                                 model, project[name], _level(params))], 'warn'),
                                             *v.notes(_not_agreed(project, params), 'warn')]),
            _asked_table('Rms at the gauges, against their rms limits', gauges, 'No rms limit'),
            *_density_table(project, params, predicted)]


# ---- the whole of it ------------------------------------------------------------------------


def mapping_gap(model: ArticleModel) -> str:
    """What is not done for an article on several shakers whose derivation mapped no field; '' for
    one shaker. A mapping reads the field, its mode shapes and the points wanted, which a
    specification does not hold."""
    if len(model.drives) < 2:
        return ''
    return (f'the article has {count_of(len(model.drives), "drive")} and its control points were '
            f'not mapped '
            'again: this derivation mapped no field to them')


def _mapped_again(project: Any, name: str, model: ArticleModel) -> tuple[list[dict], list[dict]]:
    """For an article on several shakers, the field its derivation mapped to the control points
    mapped again where the field, the mode shapes or the zone changed since, as a step: rows and
    views. The specification is not made again from it, which its own steps do."""
    gap, record = mapping_gap(model), project[name]
    steps = record.steps
    step = next((each for each in reversed(steps) if each['operation'] == MAPPING), None)
    if not gap or step is None:
        return v.notes([gap] if gap else [], 'warn'), []
    read: dict[str, list[str]] = {}
    for each in step['reads']:                          # the matrices mapped alike are of one param
        read.setdefault(each['param'], []).append(record.aliases.get(each['name'], each['name']))
    now = {param: '\n'.join(names) for param, names in read.items()}
    gone = [name for names in read.values() for name in names if name not in project]
    if gone:
        return v.notes([(f'its control points were not mapped again: {", ".join(gone)} is not in '
                        'the project')], 'warn'), []
    changed = [name for each in step['reads']
               for name in [record.aliases.get(each['name'], each['name'])]
               if content_hash(project[name]) != each['sha256']]
    if not changed:
        return v.notes([('its control points are mapped from what the field and the mode shapes '
                        'are now')]), []
    try:
        views = _ran(project, MAPPING, {**step['params'], **now, 'derivation': name})
    except ProtocolError as error:
        return v.notes([(f'{", ".join(changed)} changed since its control points were mapped, and '
                        f'they were not mapped again: {error}')], 'warn'), []
    made = ', '.join(each['name'] for each in project[name].steps[-1]['produced'])
    return v.notes([(f'{", ".join(changed)} changed since its control points were mapped; they '
                    f'are mapped again in {made}, and the specification was not made from it: '
                    'make it again from there, then tailor it')], 'warn'), views


def _ran(project: Any, op_id: str, given: Mapping[str, Any]) -> list[dict]:
    """Run one of the steps as a request would, its params the ones given here."""
    from . import projects

    op = _operation(op_id)
    return op.run(project, op.resolve(given, objects={name: projects.kind_of(obj)
                                                      for name, obj in project.items()}))


def _model_kept(project: Any, record: DerivationRecord, model: ArticleModel,
                params: Mapping[str, Any]) -> bool:
    """Whether the model a derivation is attached to last is this one, at this level."""
    attached = next((step for step in reversed(record.steps) if step['operation'] == ATTACH), None)
    return (attached is not None and attached['quality'][0]['level'] == model.level(_level(params))
            and content_hash(model) in [entry['sha256'] for entry in attached['reads']])


def tailor_specification(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.tailor_specification`: the four steps in one go. An issued derivation gets its next
    revision, its untailored steps kept and not run again; an open one goes on."""
    _agent_stands(project, params, TAILOR)
    _measured(project, params)
    name, model_name, sent = params['derivation'], params['article_model'], params.given
    record, model = project[name], project[model_name]
    steps = record.steps
    base, keep = _base(project, name, steps), _first_attach(steps)
    kept = steps[keep:]
    begin = base if record.frozen or not _model_kept(project, record, model, params) else _start(
        project, name, steps)
    with core_refusals():
        level = model.level(_level(params))
        findings = tl.model_findings(model, model_name, project[base], level)
    waiting = _waiting(None if record.frozen else record, findings)
    each = {'article_model': model_name, 'specification': base,
            **{key: params[key] for key in ('level', 'policy') if key in sent}}
    notching = {**each, 'specification': begin, **{key: params[key] for key in ('limits', 'name') if key in sent}}
    if not waiting:
        # everything that can be refused is, before a revision is started
        with core_refusals():
            tried = {**params, 'specification': begin, 'controls': ', '.join(
                () if record.frozen else tc.carried(record, 'controls') or ())}
            _outside(project, tried, _worked_notches(project, tried)[2])
    rows = []
    if record.frozen:
        agent = acting.agent()
        by = params['by'].strip() or None if agent is None else choice('agent', agent)
        with core_refusals():
            name = project.start_derivation(
                record.aliases.get(record.environment, record.environment),
                record.event_now(record.event),
                revises=name, keep=keep, by=by)
        rows += [v.row('Started', f'{name}, the revision after {record.revision}', None, 'info'),
                 v.row('Kept', f'{count_of(keep, "step")}, not run again', None, 'info')]
        rows += [v.row('Not kept', f'step {keep + k + 1}, {step["operation"]}, made after the '
                       'last tailoring', None, 'warn')
                 for k, step in enumerate(kept) if step['operation'] not in STEPS]
        kept = []
    elif params['by'].strip():
        rows.append(v.row('Not used', f'Started by, "{params["by"].strip()}": {name} is open, so no '
                          'revision is started', None, 'warn'))
    each['derivation'] = notching['derivation'] = name
    views = []
    if not kept or not _model_kept(project, record, model, params):
        views += _ran(project, ATTACH, each)
    if waiting:
        rows += [v.row('Waits for a person', said, None, 'warn') for said in waiting]
        rows.append(v.row('Next', 'Check the model again, or accept each by that name in '
                          f'{name}, then tailor {name}', None, 'info'))
        return [v.reading('Not tailored yet', rows), *views]
    views += _ran(project, NOTCHES, notching)
    made = project[name].steps[-1]['produced'][-1]['name']
    after = {**each, 'specification': made}
    views += _ran(project, FEASIBILITY, {**after, **(
        {'duration_s': params['duration_s']} if 'duration_s' in sent else {})})
    views += _ran(project, RESPONSE, after)
    mapping, shown = _mapped_again(project, name, model)
    views += shown
    rows += [v.row('Tailored', made, None, 'info'), *mapping,
             _tailored_row(tailoring_of(project, project[name])),
             v.row('Next', _to_issue(project, name, made), None, 'info')]
    return [v.reading('Tailored', rows), *views]


def _tailored_row(said: Mapping[str, Any] | None) -> dict[str, Any]:
    """What a tailoring came to against its policy, in one sentence."""
    assert said is not None
    return v.row('Policy', said['says'], None, 'pass' if said['inside'] else 'warn')


# ---- the policy -----------------------------------------------------------------------------


def _policy_bands(text: str, count: int, form: str, as_held: Callable[..., dict[str, Any]],
                  least: int, units: Sequence[str] = ()) -> list[dict[str, Any]]:
    """Bands typed one a line, their parts apart by semicolons, each as the policy holds it
    (`as_held`, given its two ends and its other parts). `least` of the parts are typed, and the
    rest may be left out. The parts after the band are in `units`, in order, bare or with it
    written."""
    out = []
    for line in text.split('\n'):
        if not line.strip():
            continue
        parts = [part.strip() for part in line.split(';', count - 1)]
        low, dash, high = parts[0].partition('-')
        wrong = bad_request(f'a band is typed as "{form}"; {line.strip()!r} is not one')
        if len(parts) < least or not dash:
            raise wrong
        for k, unit in enumerate(units[:len(parts) - 1], 1):
            if parts[k]:
                try:
                    parts[k] = repr(typed_units.quantity(parts[k], unit, f'The band {parts[0]}'))
                except ProtocolError as error:
                    raise bad_request(f'{wrong.message}: {error.message}') from None
        ends = [each.strip().removesuffix('Hz').strip() for each in (low, high)]
        try:
            out.append(as_held(*ends, *parts[1:], *[''] * (count - len(parts))))
        except ValueError:
            raise wrong from None
    return out


def _two(text: str) -> list[float]:
    low, _comma, high = text.partition(',')
    return [float(low), float(high)]


def _names_typed(text: str) -> list[str]:
    return [each.strip() for each in text.replace('\n', ',').split(',') if each.strip()]


def _classes(params: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """What the panel says of each class, as the policy holds it."""
    out: dict[str, dict[str, Any]] = {name: {'state': params[name]} for name in CLASSES}
    out['feasibility'].update(gauges=_names_typed(params['controls']),
                              response_share=params['response_share'],
                              drive_share=params['drive_share'])
    out['notches']['bands'] = _policy_bands(
        params['notch_bands'], 6, NOTCH_BAND,
        lambda low, high, deep, wide, gauge, owner, basis: {
            'low': float(low), 'high': float(high) if high else None, 'deepest_db': float(deep),
            'widest_octaves': float(wide), 'limit_channel': gauge, 'owner': owner,
            'basis': basis}, 5, ('dB', 'octaves'))
    out['reference']['bands'] = _policy_bands(
        params['cross_bands'], 3, CROSS_BAND,
        lambda low, high, coherence, phase: {
            'low': float(low), 'high': float(high), 'coherence': _two(coherence),
            'phase_deg': _two(phase) if phase else [-180.0, 180.0]}, 2)
    out['reshape'].update(gauges=_names_typed(params['match_gauges']), bands=_policy_bands(
        params['change_bands'], 3, CHANGE_BAND,
        lambda low, high, up, down: {
            'low': float(low), 'high': float(high), 'up_db': float(up),
            'down_db': float(down)}, 3, ('dB', 'dB')))
    return out


def new_tailoring_policy(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.new_tailoring_policy`: what an agent may change without asking, signed. A person's
    act: an agent is refused here as well as by its level."""
    agent = acting.agent()
    if agent is not None:
        raise refused(f'a tailoring policy is a person\'s to sign; agent "{agent}" may not',
                      'person_only')
    if not params['basis'].strip():
        raise refused('say what the limits rest on, in What the limits rest on: whoever tailors '
                      'under the policy reads it, and it is signed with it',
                      detail=of_param('basis'))
    classes = _classes(params)
    fields = {param.name: param for param in _operation('project.new_tailoring_policy').params}
    for each, bounds in CLASS_BOUNDS.items():
        typed = [fields[key].label.split(' (')[0] for key in bounds if params[each] == 'not_allowed'
                 and params[key] not in ('', None) and params[key] != fields[key].default]
        if typed:
            raise refused(f'{CLASSES[each][0]} is Not allowed, so {", ".join(typed)} would hold '
                          'nothing: choose what that class allows, or clear what was typed for it',
                          detail=of_param(each))
    with core_refusals():
        policy = TailoringPolicy(params['by'], params['deepest_db'], params['widest_octaves'],
                                 params['most'], _bands(params['never']), params['basis'],
                                 classes=classes, two_people=params['two_people'],
                                 at_station=acting.at_station())
        name = project.add(project._unique(params['name'].strip() or 'Tailoring Policy'), policy)
    return [v.reading(name, [
        v.row('What it permits', policy.permits(), None, 'info'),
        *(v.row(title, f'{CLASS_SAID[each]} Under this policy: {policy.says(each)}', None, 'info')
          for each, (title, _default) in CLASSES.items()),
        *_signers_rows(policy),
        v.row('Signed by', f'{policy.by}, {when_said(policy.at)}', None, 'info'),
        *other_name(policy.by, policy.at_station),
        v.row('Basis', policy.basis or 'Not stated', None, 'info')])]


# ---- the test series ------------------------------------------------------------------------


@nothing_changes()
def _series_views(project: Any, name: str) -> list[dict]:
    series = project[name]
    states, since = series.states(project), series.inputs_changed(project)
    rows = []
    for k, test in enumerate(series.tests, 1):
        spec, model = test['specification'], test['article_model']
        rows.append([str(k), test['name'], test['event'],
                     at_revision(spec['object'], spec['revision']), test['axis'],
                     ', '.join(f'{each["db"]:g} dB {lasting(each["duration_s"])}'
                               for each in test['levels']),
                     digits(test['required_s']),
                     '' if (stated := _stated_s(project, test)) is None else digits(stated),
                     ', '.join(test['controls']), test['control_law'],
                     '' if model is None else f'{model["name"]}, level {model["level"]}',
                     '; '.join(test['pass_conditions']), label_words(test['source']),
                     '; '.join(series.missing(test['name'])),
                     '; '.join([*states[test['name']], *since_said(since[test['name']])]),
                     'Covered' if series.covered(project, test['name']) else 'Not covered',
                     test['note']])
    run = [[test['name'], MODULES.get(test['module'], 'Not chosen'),
            f'From {test["setup"]["object"]}' if test['setup']
            else f'None: {no_setup(project, test)}', test['start_mode'] or 'Not said',
            '; '.join(f'{each["name"]} version {each["version"]}' for each in test['recipes'])
            or 'None', '; '.join(unresolved(test['recipes']))] for test in series.tests]
    signed = [_signature_row(project, series, phase, what) for phase, what in PHASES.items()]
    policy = project.get(series.policy['name']) if series.policy else None
    apart = '; '.join(each for each in (
        policy.not_standing if isinstance(policy, TailoringPolicy) else '',
        series.policy_apart(project)) if each)
    return [*_tailored_tests(project, series), *_models_rest_on(project, series),
            v.table(f'{name}, for {series.environment}', (
        'Order', 'Test', 'Event', 'Specification', 'Axis or configuration', 'Levels, in order',
        'Event lasts [s]', 'Specification\'s time on test [s]', 'Controls', 'Control law', 'Article model', 'Pass conditions', 'Values',
        'Not said yet', 'Since added', 'Tailored setup', 'Note'), rows),
        v.table('How Each Test Is Run', ('Test', 'Module', 'Setup before tailoring', 'Start', 'Recipes',
                                         'Recipes not as named'), run),
        v.reading('Terms', [v.row(short, f'{words[series.terms[term]]} '
                                  f'({_chosen_words(series.who_chose(term))})', None, 'info')
                            for term, (_title, short, words) in TERM_WORDS.items()]),
        v.table('Who Chose Each Field', ('Test', 'Field', 'Value', 'Chosen by'), [
            [test['name'], title, said or 'Not said',
             _first_up(_chosen_words(series.who_chose(field, test['name']))) if said
             else 'Nobody yet']
            for test in series.tests for field, title, said in _fields_said(test)]),
        v.reading('Policy and Signatures', [
            v.row('Policy', (series.policy['name'] if series.policy else 'None')
                  + (f': {apart}' if apart else ''), None, 'warn' if apart else 'info'),
            *_signers_rows(policy, series),
            v.row('Envelope', 'Built' if series.envelope else 'None', None, 'info'), *signed,
            *_brought_rows(series)]),
        *_times_apart(project, series),
        *([] if not series.chosen else [v.table('Who Chose', ('When', 'Change', 'Test', 'Chosen'), [
            [when_said(each['at']), _op_title(each['operation']), each['test'],
             ', '.join(f'{param_label(each["operation"], key)} ({_who(by)})'
                       for key, by in each['chosen'].items())]
            for each in series.chosen])])]


def _tailored_tests(project: Any, series: TestSeries) -> list[dict]:
    """For each test of a tailored revision: what it was tailored to, the setup it will be run
    with, and what was accepted outside the policy. Nothing where no test is tailored."""
    rows = []
    for test in series.tests:
        record = project.get(test['derivation']['name'])
        said = tailoring_of(project, record) if isinstance(record, DerivationRecord) else None
        if said is None:
            continue
        setup, why = series.tailored_setup(project, test['name'])
        spec = test['specification']
        rows.append([
            test['name'], at_revision(spec['object'], spec['revision']),
            f'None: {why}' if setup is None else
            f'{MODULES[test["module"]]}, from {spec["object"]}, {shared_digest(setup)}',
            said['says'], '; '.join(
                f'{each["reason"].rstrip(".")}: ' + (
                    'accepted by nobody' if each['accepted_by'] is None else
                    f'accepted by {each["accepted_by"]}, {each["accepted_at"]}'
                    + (f', "{each["text"]}"' if each['text'] else ''))
                for each in said['outside']) or 'Nothing'])
    return [v.table('Tailored Setups', ('Test', 'Tailored revision', 'Setup it is run with',
                                        'Tailoring', 'Outside the policy'), rows)] if rows else []


def _models_rest_on(project: Any, series: TestSeries) -> list[dict]:
    """What a person reads of each test's article model before signing: how its closing check read,
    an abrupt step of its climb, and a specification over what was measured. Nothing where there
    is none of it, or where the model is not the test's any more, which is said of the test."""
    rows = []
    for test in series.tests:
        named = test['article_model']
        model = None if named is None else project.get(named['name'])
        if not isinstance(model, ArticleModel) or model.model_hash != named['model_hash'] \
                or model.refusal is not None:
            continue
        rows += [v.row(f'{test["name"]}, {named["name"]}', said, None, 'warn')
                 for said in tl.rests_on(model, project.get(test['specification']['object']),
                                         named['level'])]
    return [v.reading('Before Relying on the Article Models', rows)] if rows else []


def _stated_s(project: Any, test: Mapping[str, Any]) -> float | None:
    """The seconds on test a test's specification was derived for; None where nothing states it."""
    record = project.get(test['derivation']['name'])
    return time_on_test(record, test['specification']['object']) \
        if isinstance(record, DerivationRecord) else None


def _times_apart(project: Any, series: TestSeries) -> list[dict]:
    """A remark for each test much shorter at its full level than the event it stands for, unless
    that is the time its specification was derived for."""
    out = []
    for test in series.tests:
        full = max((each['db'] for each in test['levels']), default=None)
        ran = sum(each['duration_s'] for each in test['levels'] if each['db'] == full)
        if ran and test['required_s'] > FAR_LONGER * ran \
                and ran < 0.999 * (_stated_s(project, test) or np.inf):
            out.append(f'{test["name"]}: {test["event"]} lasts {lasting(test["required_s"])}, and '
                       f'the '
                       f'test runs {lasting(ran)} at its highest level, '
                       f'{ran / test["required_s"]:.2g} '
                       'of it. See that the level was raised for the shorter time, or give the '
                       'test its time with Edit Test of Series')
    return [v.reading('Time on Test', v.notes(out, 'warn'))] if out else []


def _fields_said(test: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """Each field of a test that somebody chooses: its key, its title and its value in words, ''
    for none. The setup follows from the specification and the module, so nobody chooses it."""
    model = test['article_model']
    return [('name', 'Name', test['name']), ('axis', 'Axis or configuration', test['axis']),
            ('levels', 'Levels, in order', ', '.join(
                f'{each["db"]:g} dB {lasting(each["duration_s"])}' for each in test['levels'])),
            ('control_law', 'Control law', test['control_law']),
            ('article_model', 'Article model',
             '' if model is None else f'{model["name"]}, level {model["level"]}'),
            ('pass_conditions', 'Pass conditions', '; '.join(test['pass_conditions'])),
            ('module', 'Module', MODULES.get(test['module'], '')),
            ('start_mode', 'Start', test['start_mode']),
            ('recipes', 'Recipes', '; '.join(
                f'{each["name"]} version {each["version"]}' for each in test['recipes'])),
            ('note', 'Note', test['note'])]


def _chosen_words(who: Mapping[str, Any] | None) -> str:
    """Who chose a value: a person, an agent by its name, or a default."""
    if who is None:
        return 'not recorded'
    said = f'agent {who["name"]}' if who['by'] == 'agent' else f'a {who["by"]}'
    return said + (f', as the file agent {who["brought_by"]} brought says'
                   if 'brought_by' in who else '')


def _first_up(said: str) -> str:
    return said[:1].upper() + said[1:]


def _brought_rows(obj: Any) -> list[dict[str, Any]]:
    """How an object with a person's acts in it was imported; none for one made here."""
    said = says(obj)
    return [v.row('Import', said, None, 'warn' if waits(obj) else 'info')] if said else []


def _signers_rows(policy: Any, series: TestSeries | None = None) -> list[dict[str, Any]]:
    """Who a policy says may give the two signatures of a series, and whether one person gave
    both of `series`; none without a policy."""
    if not isinstance(policy, TailoringPolicy):
        return []
    one = series is not None and series.one_signer()
    return [v.row('Who signs a series', TWO_PEOPLE[policy.signers] + (
        ' The policy does not say, and is read so.' if policy.two_people is None else '') + (
        ' Both signatures here are by the same person.' if one else ''), None, 'info')]


def _signature_row(project: Any, series: TestSeries, phase: str, what: str) -> dict[str, Any]:
    """Whether a phase is signed, by whom, and in words what is not as it was signed, or why it
    does not count."""
    held, earlier = series.signed(phase), series.signed_earlier(phase)
    if held is not None:
        since, one = series.changed_since(phase), series.one_name(project)
        words = f', "{held["text"]}"' if held['text'] else ''
        return v.row(f'Signed: {what}', f'{held["by"]}, {when_said(held["at"])}{words}' + (
            f', at the station of {held["at_station"]}' if held.get('at_station') else '') + (
            f'. Not as it was signed: {"; ".join(since)}' if since else '')
            + (f'. It does not count: {one}' if one else ''), None,
            'warn' if since or one else 'info')
    if waits(series) and any(each['phase'] == phase for each in series.signatures):
        return v.row(f'Signed: {what}', f'The signature was {WAITS}', None, 'warn')
    return v.row(f'Signed: {what}', 'Not signed' if earlier is None else
                 f'{earlier["by"]}, {when_said(earlier["at"])}: {SIGN_AGAIN}', None, 'warn')


def _hashes_covered(series: TestSeries, phase: str) -> dict[str, Any]:
    """Every hash the last signature of a phase covers, whole: a person signs what is shown, and
    part of a hash names nothing. The setup and the recipes are inside the hash of what is said of
    their test, and are listed beside it."""
    held = series.signed(phase)
    assert held is not None
    rows = [('', 'Policy', held['policy']), ('', 'Envelope', held['envelope'])]
    for each in held['tests']:
        test = series.test(each['name'])
        rows += [(each['name'], what, sha256) for what, sha256 in (
            ('What is said of the test', each['said']),
            ('Setup before tailoring', test['setup'] and test['setup']['sha256']),
            *((f'Recipe {recipe["name"]} version {recipe["version"]}', recipe['digest'])
              for recipe in test['recipes']),
            ('Specification', each['specification']), ('Derivation', each['derivation']),
            ('Article model', each.get('article_model')), ('Tailored setup', each.get('setup')))]
    return v.table('Hashes Covered', ('Test', 'What', 'SHA-256'),
                   [list(row) for row in rows if row[2]])


def _tried(series: TestSeries) -> TestSeries:
    """A copy of a series to change first, so that a change refused leaves the series alone."""
    out = TestSeries.from_dict(series.as_dict())
    out.brought = series.brought
    return out


def _said_of_test(params: Mapping[str, Any]) -> dict[str, Any]:
    out = {key: params[key] for key in ('axis', 'control_law', 'note', 'start_mode')
           if params[key].strip()}
    if params['levels'].strip():
        out['levels'] = _levels(params['levels'])
    if params['pass_conditions'].strip():
        out['pass_conditions'] = params['pass_conditions'].split('\n')
    if params['recipes'].strip():
        out['recipes'] = _recipes(params['recipes'])
    return out


def _who_chose(series: TestSeries, op_id: str, params: Resolved, test: str = '',
               followed: Sequence[str] = (), was: str = '') -> None:
    """Keep in a series who chose what was sent to an operation that changed it, and which of the
    terms it was made with are defaults. A field sent blank stays as it was, so nobody chose it;
    what `followed` from a later revision is a default; and `was` is the name a test had."""
    made = op_id == ts.MADE
    chosen = chosen_by([name for name in params if name != 'series' and (
        (name in params.given and params[name] not in ('', None, False))
        or (made and name in TERMS))], params.given)
    series.record_choice(op_id, test, {
        **{name: choice('default') for name in followed}, **chosen}, was)


def new_test_series(project: Any, params: Resolved) -> list[dict]:
    """`project.new_test_series`: a test for each specification issued from a service life, in the
    order of its events."""
    name = params['environment']
    life = project[name]
    order = [event['name'] for event in life.events]
    issued = sorted(life.specifications, key=lambda each: order.index(each['event']))
    if not issued:
        raise refused(f'{name} has issued no specification, and a test runs an issued one')
    with core_refusals():
        series = TestSeries(name, params['title'], params['notes'],
                            **{term: params[term] for term in TERMS})
        for each in issued:
            series.add(project, each['name'])
        _who_chose(series, 'project.new_test_series', params)
        added = project.add(project._unique(
            params['name'].strip() or after(name, 'Test Series')), series)
    return _series_views(project, added)


def add_series_test(project: Any, params: Resolved) -> list[dict]:
    """`project.add_series_test`: one more test at the end, of the last revision issued."""
    name = params['series']
    said = _said_of_test(params)
    _measured(project, params)
    with core_refusals():
        added = project[name].add(project, params['specification'], params['name'],
                                  params['article_model'], _level(params), params['module'],
                                  **said)
    _who_chose(project[name], 'project.add_series_test', params, added)
    return _series_views(project, name)


def _to_clear(typed: str, change: Mapping[str, Any]) -> list[str]:
    """The fields of a test asked to be cleared, by name or title. One that is typed as well, or
    is no field, is refused: a field blank in the form stays as it is."""
    titles = {title.lower(): key for key, title in CLEARED.items()}
    out = []
    for each in _names_typed(typed):
        key = each if each in CLEARED else titles.get(each.lower())
        if key is None:
            raise refused(f'{each} is no field of a test that can be cleared; those are '
                          f'{", ".join(CLEARED.values())}')
        if key in change:
            raise refused(f'{CLEARED[key]} is typed and asked to be cleared; do one of them')
        out.append(key)
    return out


def edit_series_test(project: Any, params: Resolved) -> list[dict]:
    """`project.edit_series_test`: what is left blank stays as it is."""
    change = _said_of_test(params)
    clear = _to_clear(params['clear'], change)
    change.update({key: [] if key in ('levels', 'pass_conditions', 'recipes') else ''
                   for key in clear})
    for key in ('new_name', 'before'):
        if params[key].strip():
            change[key] = params[key].strip()
    if not change and not params['latest'] and not params['module']:
        raise refused('nothing was given to change', detail=of_param(*(
            param for param in params if param not in ('series', 'test'))))
    series = project[params['series']]
    tried = _tried(series)
    with core_refusals():
        if params['latest']:
            tried.renew(project, params['test'])
        if params['module']:
            tried.set_module(project, params['test'], params['module'])
        if change:
            tried.edit(params['test'], **change)
        project.check_not_issued(params['series'])
    before = series.test(params['test'])['module']
    series.tests = tried.tests
    now_named = change.get('new_name', params['test'])
    _who_chose(series, 'project.edit_series_test', params, now_named, [] if not params['latest'] else [
        'article_model', *(['module'] if series.test(now_named)['module'] != before else [])],
        params['test'])
    if change:
        project.record_call(params['series'], 'edit', params['test'], **change)
    return _series_views(project, params['series'])


def set_series_terms(project: Any, params: Resolved) -> list[dict]:
    """`project.set_series_terms`: what a runner does by itself, and who runs the series. What is
    left blank stays as it is."""
    change = {term: params[term] for term in TERMS if params[term]}
    if not change:
        raise refused('nothing was given to change', detail=of_param(*TERMS))
    _edited(project, params['series'], 'set_terms', **change)
    _who_chose(project[params['series']], 'project.set_series_terms', params)
    return _series_views(project, params['series'])


def remove_series_test(project: Any, params: Resolved) -> list[dict]:
    """`project.remove_series_test`: an agent takes none out of a series that is not signed."""
    person_takes_out(project, params['series'], params['test'])
    _edited(project, params['series'], 'remove', params['test'])
    _who_chose(project[params['series']], 'project.remove_series_test', params, params['test'])
    return _series_views(project, params['series'])


def test_series(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.test_series`: the tests in order, what each still needs, and what changed since."""
    return _series_views(project, params['series'])


def _a_person(what: str) -> None:
    agent = acting.agent()
    if agent is not None:
        raise refused(f'{what} is a person\'s act; agent "{agent}" may not', 'person_only')


def _signed_reads(project: Any, scratch: Any, _params: dict[str, Any]) -> None:
    """Put on a preview's copy what a signature is held against: the rest of the project, each
    object a copy that shares its samples, which signing does not change."""
    for name, held in project.items():
        if name not in scratch:
            scratch.add(name, copy.copy(held))


def sign_test_series(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.sign_test_series`: a person signs a series, before the article is measured or on
    the exact tailored setups. An agent is refused here as well as by its level."""
    _a_person('signing a test series')
    series = project[params['series']]
    tried = _tried(series)
    with core_refusals():
        if params['policy']:
            tried.set_policy(project, params['policy'])
        tried.sign(project, params['phase'], params['by'], params['said'], acting.at_station())
        project.check_not_issued(params['series'])
    series.policy, series.envelope = tried.policy, tried.envelope
    series.signatures = tried.signatures
    held = series.signed(params['phase']) or {}
    said = other_name(held.get('by', ''), held.get('at_station', ''))
    if params['phase'] == 'before_measuring':
        said += [v.row(f'{test["name"]} does not say yet', ', '.join(series.missing(test['name']))
                       + ': say it with Edit Test of Series and sign again, since the signature on '
                       'the tailored setups needs it and saying it later ends this one', None, 'warn')
                 for test in series.tests if series.missing(test['name'])]
    return [*([v.reading('To Look At', said)] if said else []),
            *_series_views(project, params['series']), _hashes_covered(series, params['phase'])]


def build_series_envelope(project: Any, params: Resolved) -> list[dict]:
    """`project.build_series_envelope`: the highest reference any revision of a series may
    have."""
    series = project[params['series']]
    tried = _tried(series)
    with core_refusals():
        if params['policy']:
            tried.set_policy(project, params['policy'])
        tried.set_envelope(project)
        project.check_not_issued(params['series'])
    series.policy, series.envelope = tried.policy, tried.envelope
    assert series.envelope is not None
    _who_chose(series, 'project.build_series_envelope', params)
    return [*_highest_views('Envelope', series.envelope), *_series_views(project, params['series'])]


def _highest_views(title: str, held: Mapping[str, Any]) -> list[dict]:
    f = np.array(held['frequency'], dtype=float)
    views = []
    for gauge in held['gauges']:
        values = np.array([np.nan if each is None else each for each in gauge['density']],
                          dtype=float)
        there = np.isfinite(values)
        views.append(v.spectrum(
            f'{title}, {gauge["dof"]} ({gauge["role"]})', v.axis('Frequency', 'Hz', 'log'),
            v.axis('PSD', gauge['unit'], 'log'),
            [v.series(gauge['dof'], 'reference', f[there], values[there])]))
    if held['left_out']:
        views.append(v.table('Left Out', ('Test', 'Why'),
                             [[each['test'], each['why']] for each in held['left_out']]))
    return views


def check_series_envelope(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.check_series_envelope`: whether a revision is inside the envelope of a series."""
    series, name = project[params['series']], params['specification']
    if series.envelope is None:
        raise refused(f'{params["series"]} has no envelope: build one with Build Series Envelope')
    if not name:
        if params['derivation']:
            raise refused('a derivation is read with the specification it gave: name that too, or '
                          'leave both blank to check what each test runs',
                          detail=of_param('specification'))
        with core_refusals():
            found = series.outside_envelope(project)
        return [v.reading(f'{params["series"]} Against Its Envelope', [
            row for test in series.tests for row in (
                [v.row(test['name'], f'{test["specification"]["object"]}: left out of the envelope',
                       None, 'info')] if test['name'] not in found else
                [v.row(test['name'], f'{test["specification"]["object"]}: '
                       + ('Outside' if found[test['name']] else 'Inside'), None,
                       'warn' if found[test['name']] else 'pass'),
                 *v.notes(found[test['name']], 'warn')])])]
    if any(str(each).startswith(PREDICTED) for each in np.atleast_1d(project[name].comment)):
        raise refused(f'{name} is a predicted response, and an envelope is of what a test is '
                      'controlled to: name the specification it was predicted from',
                      detail=of_param('specification'))
    record = project.get(params['derivation']) if params['derivation'] else None
    with core_refusals():
        over = se.outside(series.envelope, project[name],
                          [] if record is None else tc.carried(record, 'limit_channels') or [])
    return [v.reading(f'{name} Against the Envelope', [
        v.row('Result', 'Outside' if over else 'Inside', None, 'warn' if over else 'pass'),
        *v.notes(over, 'warn')])]


def series_needs(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.series_needs`: what measuring the article needs to know of a series
    (`core.series_envelope.needs`, which gives a script the same as plain data)."""
    series = project[params['series']]
    with core_refusals():
        held = se.needs(series, project)
        policy = series.policy_in(project)
    said = []
    for each in held['exposure']:
        how = each['counted_with']
        said.append([each['test'], 'Not stated' if how is None else how['method'],
                     '' if how is None else f'{how["b"]:g}', '' if how is None else
                     f'{how["q"]:g}', '' if how is None else how['basis']])
    return [*_highest_views('Highest Asked For', held['highest']),
            v.table('Gauges', ('Gauge', 'Node', 'Direction', 'Role'),
                    [[each['dof'], str(each['node'] or ''), each['direction'],
                      each['role'].title()] for each in held['roles']]),
            v.table('Response Limits', ('Test', 'Gauge', 'From [Hz]', 'To [Hz]', 'Unit',
                                        'Limit (Hz: density)', 'Owner'),
                    [[each['test'], each['dof'], digits(each['low']),
                      '' if each['high'] is None else digits(each['high']), each['unit'],
                      'Not known' if each['limit'] is None else
                      ', '.join(f'{digits(x)}: {digits(y)}' for x, y in each['limit']), each['owner']]
                     for each in held['limits']]),
            v.table('Counting Exposure', ('Test', 'Method', 'Exponent on the RMS', 'Q', 'Basis'),
                    said),
            v.reading('Tailoring Policy', [v.row('Policy', 'None', None, 'warn')] if policy is None
                      else [*(v.row(title, policy.says(each), None, 'info')
                              for each, (title, _default) in CLASSES.items()),
                            *_signers_rows(policy)])]


def pretest_exposure(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.pretest_exposure`: what measuring the article put on it, as a share of the damage
    of a test. It is reported: nothing is recorded and no test is shortened."""
    series = project[params['series']]
    with core_refusals():
        test = series.test(params['test'])
        spec = project.get(test['specification']['object'])
        if not isinstance(spec, Psd) or getattr(spec, 'narrowbands', ()):
            raise ValueError(f'{test["name"]} does not run a random spectrum, and only one is '
                             'counted')
        model_name = params['article_model'] or (test['article_model'] or {}).get('name')
        if not model_name or not isinstance(project.get(model_name), ArticleModel):
            raise Needs(f'{test["name"]} names no article model; choose one', 'article_model')
        record = project.get(test['derivation']['name'])
        how = se.damage_method(record if isinstance(record, DerivationRecord) else None)
        if params['b'] is None and params['q'] is None:
            if how is None:
                raise Needs('the specification was derived without counting damage, so it '
                            'has no exponent to count this with; give the exponent and Q',
                            'b', 'q')
            b, q, whose = how['b'], how['q'], 'the specification\'s own'
        elif params['b'] is None or params['q'] is None:
            raise Needs('give the exponent and Q together',
                        'b' if params['b'] is None else 'q')
        else:
            b, q, whose = params['b'], params['q'], 'as given'
        stated = _stated_s(project, test)
        levels = test['levels'] or [{'db': 0.0, 'duration_s': stated or test['required_s']}]
        rows, notes = se.pretest_share(project[model_name], spec, levels, b, q)
    if not test['levels']:
        notes.append('the test names no level yet, so it is taken at 0 dB for '
                     + (f'{lasting(stated)}, the time on test its specification was derived for'
                        if stated else f'{lasting(test["required_s"])}, as long as the event lasts '
                        'in all: its specification states no time on test'))
    return [v.table('Pretest Exposure', ('Control', 'Level', 'Time [s]', 'Share of the test\'s damage'),
                    [row for each in rows for row in (
                        *([each['dof'], str(level['level']) if level['what'] == 'level' else
                           f'{level["what"].capitalize()} survey, at level {level["level"]}',
                           _AT_LEAST[level['at_least']] + digits(level['seconds']),
                           _AT_LEAST[level['at_least']] + digits(level['share'])]
                          for level in each['levels']),
                        [each['dof'], 'All, together', '', _AT_LEAST[each['at_least']]
                         + f'{digits(each["share"])} at {hertz(each["frequency"])}'])]),
            v.reading('Counted With', [
                v.row('Exponent on the rms and Q', f'b = {b:g}, Q = {q:g}, {whose}', None, 'info'),
                v.row('With the pretest', ', '.join(
                    f'{_AT_LEAST[each["at_least"]]}{digits(1 + each["share"])} of the test\'s damage at {each["dof"]}'
                    for each in rows) or 'Not counted', None, 'info'),
                v.row('Effect', 'Reported only: no test is shortened, and its owner decides '
                      'whether it counts', None, 'info'), *v.notes(notes)])]


#: what a person who writes a series to a file has to know before taking it to a test
NOT_LOADED = ('the Test Series board does not load this file yet: it is a record of the series, and '
              'Read Test Series reads it back into a project. To run the tests, build the series '
              'on the board from the setups saved for them')


def write_test_series(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.write_test_series`: a series as a file."""
    path = params['path'].strip()
    if not path:
        raise bad_request('a test series is written to a file', of_param('path'))
    if not path.lower().endswith('.json'):
        path += '.json'
    with core_refusals():
        written = ts.write(project[params['series']], path, project)
    return [v.reading('Test Series File', [v.row('Written', written, None, 'info'),
                                           *v.notes([NOT_LOADED], 'info')])]


def read_test_series(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.read_test_series`: a series from its file. A signature in a file is as good as the
    person who brings it: one an agent brings holds nothing until a person confirms it."""
    if not params['path'].strip():
        raise bad_request('a test series is read from its file', of_param('path'))
    with core_refusals():
        series = ts.read(params['path'].strip())
    if acting.agent() is not None:
        # who chose what is as the file says, which the agent may have written
        series.record_choice(ts.BROUGHT, '', {'path': choice('agent', acting.agent())})
    with core_refusals():
        added = project.add(project._unique(
            params['name'].strip() or series.title or 'Test Series'), series)
    bring_in.marked(project, [added], params['path'].strip())
    return _series_views(project, added)


OPERATIONS = all_whole((
    Operation(
        id='project.import_article_model', title='Import Article Model', workspace='specify',
        summary='Read a measured model of a test article from its folder, and the ledger of its '
                'checks from a file when there is one. A model with no check on its own setup is '
                'not taken as current.',
        params=(Param('path', 'Model folder', 'string', path=True),
                Param('ledger_path', 'Check ledger', 'string', default='', path=True), NAME),
        outputs=('reading', 'table'), run=import_article_model),
    Operation(
        id='project.set_model_ledger', title='Update Model Checks', workspace='specify',
        summary='Take a longer check ledger for an article model, and list the derivations that '
                'rest on another check. What was measured does not change.',
        params=(MODEL, Param('path', 'Check ledger', 'string', path=True)),
        outputs=('reading', 'table'), run=set_model_ledger, edits=True),
    Operation(
        id='project.new_tailoring_policy', title='Sign Tailoring Policy', workspace='specify',
        summary='What a tailoring may change, class by class: not at all, with a person, or '
                'without one inside the bounds stated. Each class is not allowed until you choose '
                'otherwise. It is signed by name. No bound has a '
                f'published source, so none is filled in. Bands are typed one a line: "{NOTCH_BAND}" '
                f'for a notch, its limit channel blank where none enforces it; "{CROSS_BAND}" for '
                f'cross terms; "{CHANGE_BAND}" for the levels.',
        params=(Param('by', 'Signed by', 'string'), SIGNERS, *CLASS_PARAMS,
                Param('deepest_db', 'Deepest notch at every frequency', 'number', unit='dB',
                      default=None, min=0.0, required_when='a widest notch is typed'),
                Param('widest_octaves', 'Widest notch at every frequency', 'number',
                      unit='octaves', default=None, min=0.0,
                      required_when='a deepest notch is typed'),
                Param('most', 'Most notches', 'integer', default=None, min=0, step=1),
                Param('never', 'No notch in (Hz, "20-50, 300-320")', 'string', default=''),
                Param('basis', 'What the limits rest on', 'string'), NAME),
        outputs=('reading',), run=new_tailoring_policy, previews=True),
    Operation(
        id=TAILOR, title='Tailor to Article', workspace='specify',
        summary='Attach an article model to a derivation, notch its specification at the '
                'article\'s resonances where a gauge would be over its limit, hold the drives to '
                'the station and predict the gauges, each as a step. An issued derivation gets its '
                'next revision; what was issued stays. No level is raised. ' + LIMITS_HELP,
        params=(Param('derivation', 'Derivation', 'enum',
                      options_from='objects:derivation_record'), MODEL, LEVEL, LIMITS, POLICY,
                TIME, NAME, Param('by', 'Started by', 'string', default='')),
        outputs=('reading', 'spectrum', 'table'), run=tailor_specification, edits=True),
    Operation(
        id=ATTACH, title='Attach Article Model', workspace='specify',
        summary='Name the article model a derivation is tailored to, by its hash, the level read '
                'and its last check. A model that is not current, or does not hold the '
                'specification\'s band, waits for a person.',
        params=(SPECIFICATION, MODEL, LEVEL, POLICY, INSIDE),
        outputs=('reading',), run=attach_article_model),
    Operation(
        id=CONTROLS, title='Choose Control Set', workspace='specify',
        summary='Which of the specification\'s gauges the test is controlled at, of those the '
                'policy names. Blank takes every one it names. No level changes, and the control '
                'law stays as the test names it.',
        params=(SPECIFICATION, MODEL, LEVEL,
                Param('controls', 'Gauges to control at', 'string', default=''), POLICY, INSIDE),
        outputs=('reading',), run=tailor_controls, previews=True),
    Operation(
        id=REFERENCE, title='Fill Cross Terms', workspace='specify',
        summary='Put a specification that gives only levels on the article model\'s lines and '
                'fill the cross terms it left open, inside the policy\'s coherence and phase '
                'bounds. No level changes. The buzz test takes its low-level data from the article '
                'model: the frequency responses the station identified on the mounted article, with '
                'uncorrelated drives of one size. With no level given it reads the lowest the model '
                'has, since it is a low-level run, and the other fills read the highest. The step '
                'names the level. No fill is chosen for you: which does best depends on the case. '
                + CROSS_READING,
        params=(SPECIFICATION, MODEL, replace(LEVEL, label='Level of the model (-1: its highest, or '
                                              'its lowest for the buzz test)'),
                Param('cross', 'Cross terms (choose one: none is filled in, since the choice '
                               'changes the test)', 'enum', options=(
                    Option('measured', 'The article\'s own, as measured'),
                    Option('buzz_test', 'Buzz test, from the station\'s identification'),
                    Option('minimum_drive', 'Least drive that gives the levels'),
                    Option('none', 'None: zero coherence'))),
                CONTROL_SET, POLICY, NAME, INSIDE),
        outputs=('reading', 'spectrum', 'heatmap'), run=tailor_reference, previews=True),
    Operation(
        id=LEVELS, title='Match Field Response', workspace='specify',
        summary='Run the derivation again with its field data taken to the control through the '
                'article model, so the gauges the policy names have their field response. The '
                'margin, the duration and the statistics are kept. An agent may prepare it; it '
                'takes a person\'s approval to issue.',
        params=(SPECIFICATION, MODEL, LEVEL, POLICY,
                Param('sources', 'Read from (as the derivation has them)', 'string', default=''),
                NAME, INSIDE),
        outputs=('spectrum', 'reading'), run=tailor_levels),
    Operation(
        id=NOTCHES, title='Notch at Resonances', workspace='specify',
        summary='A copy of the specification lowered at the article\'s resonances just enough to '
                'hold each limited gauge at its limit. A response over its limit elsewhere is '
                'said, and no notch is made for it. ' + LIMITS_HELP,
        params=(SPECIFICATION, MODEL, LEVEL, LIMITS, CONTROL_SET, POLICY, NAME, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=tailor_notches, previews=True),
    Operation(
        id=FEASIBILITY, title='Check Station', workspace='specify',
        summary='The drives a specification takes on the article, through its model, against the '
                'station limits the model holds.',
        params=(SPECIFICATION, MODEL, LEVEL, TIME, CONTROL_SET, POLICY, INSIDE),
        outputs=('reading', 'table'), run=tailor_feasibility, previews=True),
    Operation(
        id=RESPONSE, title='Predict Gauges', workspace='specify',
        summary='The response a specification gives at every gauge of the article, through its '
                'model, as densities marked as a prediction.',
        params=(SPECIFICATION, MODEL, LEVEL, NAME, CONTROL_SET, POLICY, INSIDE),
        outputs=('reading', 'table'), run=tailor_response, previews=True),
    Operation(
        id='project.new_test_series', title='Make Test Series', workspace='specify',
        summary='The tests to run for a service life, one for each specification issued from it, '
                'in the order of its events. What nobody has said is left blank and listed.',
        params=(Param('environment', 'Environment', 'enum', options_from='objects:environment'),
                NAME, Param('title', 'Title', 'string', default=''),
                Param('notes', 'Notes', 'string', default=''),
                *_terms({'on_drifted': 'person', 'on_compared': 'person', 'run_by': 'person'})),
        outputs=('table', 'reading'), run=new_test_series),
    Operation(
        id='project.add_series_test', title='Add Test to Series', workspace='specify',
        summary='Add a test of the last revision issued of a specification to a series: on which '
                'axis, at which levels in order, against which article model, and what passes. A '
                'level is in dB from the specification, "-12: 60, -6: 60, 0: 600" with its '
                'seconds, and never above 0. Its setup comes with the module that runs it; where '
                'more than one module can, choose one.',
        params=(SERIES, Param('specification', 'Issued specification', 'enum',
                              options_from='objects:specification|shock_specification|'
                                           'transient_specification|sine_sweep_specification|psd'),
                NAME, Param('article_model', 'Article model', 'enum', default='',
                            options_from='objects:article_model'), LEVEL, *SAID),
        outputs=('table', 'reading'), run=add_series_test, edits=True),
    Operation(
        id='project.edit_series_test', title='Edit Test of Series', workspace='specify',
        summary='Change what is said of a test, its name or its place. What is blank stays as it '
                'is; to leave a field with nothing, name it under Clear.',
        params=(SERIES, TEST, *SAID, Param('new_name', 'New name', 'string', default=''),
                Param('before', 'Place before', 'string', default=''),
                Param('latest', 'Take the last revision issued', 'boolean', default=False),
                Param('clear', 'Clear (fields to leave with nothing: '
                      + ', '.join(CLEARED.values()) + ')', 'string', default='')),
        outputs=('table', 'reading'), run=edit_series_test, edits=True),
    Operation(
        id='project.set_series_terms', title='Set Series Terms', workspace='specify',
        summary='Who runs a series, and what a runner does after a check of the article that '
                'reads Drifted or Compared Only: go on in steps, or stop for a person. The terms '
                'are signed with the series, so a change asks for the signature again.',
        params=(SERIES, *_terms(dict.fromkeys(TERMS, ''), Option('', 'As it is'))),
        outputs=('table', 'reading'), run=set_series_terms, edits=True),
    Operation(
        id='project.sign_test_series', title='Sign Test Series', workspace='specify',
        summary='A person signs a series twice: before the article is measured, on the tests, the '
                'terms and the policy tailoring is held to, and again on the exact tailored setups. Each '
                'signature names by hash what it covers, so a revision made after it is not '
                'covered.',
        params=(SERIES, Param('phase', 'Signed', 'enum', options=(
                    Option('before_measuring', 'Before measuring: the series and its policy'),
                    Option('tailored_setups', 'The exact tailored setups'))),
                Param('by', 'Signed by', 'string'), POLICY,
                Param('said', 'In their words', 'string', default='')),
        outputs=('table', 'reading'), run=sign_test_series, edits=True, previews=True,
        preview_reads=_signed_reads),
    Operation(
        id='project.build_series_envelope', title='Build Series Envelope', workspace='specify',
        summary='The highest reference any revision of a series may have at each gauge: the '
                'highest over the revisions its tests run, raised by the most the policy lets a '
                'level rise in each band. A series need not have one.',
        params=(SERIES, POLICY), outputs=('spectrum', 'table', 'reading'),
        run=build_series_envelope, edits=True),
    Operation(
        id='project.check_series_envelope', title='Check Against Envelope', workspace='specify',
        summary='Whether a tailored revision is inside the envelope of a series, and where it is '
                'not.',
        params=(SERIES, replace(SPECIFICATION, label='Specification (blank: what each test runs)',
                                default='', picks='series.revisions'),
                Param('derivation', 'Its derivation', 'enum', default='',
                                             options_from='objects:derivation_record')),
        outputs=('reading',), run=check_series_envelope),
    Operation(
        id='project.series_needs', title='What Measuring Needs', workspace='specify',
        summary='What a measurement of the article needs of a series: the highest response asked '
                'for at each gauge, each gauge\'s role, the response limits the specifications '
                'carry, the policy, and how exposure is to be counted.',
        params=(SERIES,), outputs=('spectrum', 'table', 'reading'), run=series_needs),
    Operation(
        id='project.pretest_exposure', title='Count Pretest Exposure', workspace='specify',
        summary='What measuring the article put on it, as a share of the damage of a test, by the '
                'exponent the specification was derived with. Reported only: no test is '
                'shortened.',
        params=(SERIES, TEST, Param('article_model', 'Article model (blank: the test\'s)', 'enum',
                                    default='', options_from='objects:article_model',
                                    required_when='the test names no article model'),
                Param('b', 'Fatigue exponent b, on the rms', 'number', default=None, min=1.0,
                      required_when='Q is typed, or the specification was derived without counting damage'),
                Param('q', 'Q', 'number', default=None, min=Q_RANGE[0], max=Q_RANGE[1],
                      required_when='the exponent is typed, or the specification was derived without counting damage')),
        outputs=('table', 'reading'), run=pretest_exposure),
    Operation(
        id='project.write_test_series', title='Write Test Series', workspace='specify',
        summary='Write a series, with its policy\'s name, envelope and signatures and '
                'each test\'s setup whole, as a JSON file. The Test Series board does not load '
                'this file yet: build the series there from the saved setups of its tests.',
        params=(SERIES, Param('path', 'File', 'string', path=True)), outputs=('reading',),
        run=write_test_series),
    Operation(
        id='project.read_test_series', title='Read Test Series', workspace='specify',
        summary='Read a series from its file.', params=(Param('path', 'File', 'string', path=True), NAME),
        outputs=('table', 'reading'), run=read_test_series),
    Operation(
        id='project.remove_series_test', title='Remove Test of Series', workspace='specify',
        summary='Take a test out of a series. Its specification stays.',
        params=(SERIES, TEST), outputs=('table', 'reading'), run=remove_series_test, edits=True),
    Operation(
        id='project.test_series', title='Test Series', workspace='specify',
        summary='The tests of a series in order, what nobody has said of each yet, and what '
                'changed since it was added.',
        params=(SERIES,), outputs=('table', 'reading'), run=test_series),
))
