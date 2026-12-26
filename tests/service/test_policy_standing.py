"""A policy or a series whose signature does not stand holds nothing: an agent does not tailor on
it, and what a person tailors says so."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hertzforge.core.data import HARDWARE, SIM
from hertzforge.core.derivation import replay
from hertzforge.core.tailoring_policy import TailoringPolicy
from hertzforge.core.test_series import OLDER_FORMAT, OLDER_KEYS, TERMS, TestSeries
from hertzforge.report.derivation import derivation_blocks
from hertzforge.service import ops_specify_tailor as ops
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.tailored_revision import tailored_revision

from .test_environment_ops import run
from .test_specify_agents import ask, judged
from .test_specify_tailor import (
    AGREED,
    RESHAPE,
    _issue,
    cache,  # noqa: F401
    on_two_drives,
    policy_of,
    project,  # noqa: F401
    series_of,
    sign,
    step_of,
    tailored,
    with_field_response,
)

AGAIN = 'signed under an earlier format; sign again'
GIVEN = {'derivation': 'Record', 'article_model': 'Bracket', 'policy': 'Policy',
         'specification': 'Spec'}
NEXT = {**GIVEN, 'derivation': 'Next'}


def older(p, name='Policy'):
    """Put the policy as one signed under the format before."""
    held = p[name].as_dict()
    p[name] = TailoringPolicy.from_dict({**held, 'format': 'hertzforge-tailoring-policy/2'})
    return p


def refusal(call, *args, **given):
    with pytest.raises(ProtocolError) as refused:
        call(*args, **given)
    assert refused.value.reason == 'person_only'
    return str(refused.value)


def test_a_policy_nobody_signed_cannot_be():
    with pytest.raises(ValueError, match='who'):
        TailoringPolicy(' ')
    assert policy_of().not_standing == ''


@pytest.mark.parametrize('op', [
    ops.ATTACH, ops.CONTROLS, ops.REFERENCE, ops.NOTCHES, ops.FEASIBILITY, ops.RESPONSE])
def test_an_agent_is_refused_each_step_under_a_policy_that_does_not_stand(op):
    p = older(on_two_drives(feasibility={'gauges': ['101Z+', '111Z+']}))
    before, names = p['Record'].steps, list(p)
    given = {**GIVEN, **({'cross': 'none'} if op == ops.REFERENCE else {})}
    said = refusal(run, p, op, 'Helper', **given)
    assert f'Policy was {AGAIN}' in said and 'person' in said
    assert p['Record'].steps == before and list(p) == names


def test_an_agent_is_refused_the_levels_under_a_policy_that_does_not_stand():
    p = older(with_field_response(up=60.0, down=60.0))
    assert f'Policy was {AGAIN}' in refusal(run, p, ops.LEVELS, 'Helper', **RESHAPE)


def test_an_agent_is_refused_the_whole_pass_and_its_preview(project):  # noqa: F811
    older(project)
    names = list(project)
    assert f'Policy was {AGAIN}' in refusal(tailored, project, 'Helper', policy='Policy')
    p = older(on_two_drives())
    assert f'Policy was {AGAIN}' in refusal(ask, p, 'Helper', ops.FEASIBILITY, preview=True, **GIVEN)
    assert list(project) == names


def test_what_a_person_tailors_says_that_no_policy_stood(project):  # noqa: F811
    # one that would not allow it, were it to hold anything
    project['Policy'] = policy_of(notches={'state': 'not_allowed', 'bands': [AGREED]})
    older(project)
    (name, made, _), _ = tailored(project, policy='Policy')
    step = step_of(project, name, ops.NOTCHES)
    assert step['note'].endswith(f'tailored with no standing policy: Policy was {AGAIN}')
    assert {'record': 'Policy', 'no_standing_policy': f'Policy was {AGAIN}'} in step['quality']
    # nothing was judged by it, and neither is it judged later
    assert not [each for entry in step['quality'] for each in entry.get('findings', ())
                if each['kind'] == 'outside_policy']
    series = series_of(project)
    _issue(project, name, made)
    run(project, 'project.edit_series_test', series='Series', test='Spec', latest=True)
    given = tailored_revision(project, series, 'Spec')
    assert given['outside_policy'] is None
    assert given['reasons']['outside_policy'] == f'no standing policy: Policy was {AGAIN}'


def test_the_recipe_does_not_pass_a_tailoring_under_a_policy_that_does_not_stand(project):  # noqa: F811
    older(project)
    (name, *_), _ = tailored(project, policy='Policy')
    said = judged('specify.tailored_in_policy', project, derivation=name)
    assert said['verdict'] != 'pass'


def test_a_tailoring_from_before_this_was_recorded_is_not_judged_either(
        project, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ops, '_said_not_standing', lambda *_args: None)
    older(project)
    (name, made, _), _ = tailored(project, policy='Policy')
    series = series_of(project)
    _issue(project, name, made)
    run(project, 'project.edit_series_test', series='Series', test='Spec', latest=True)
    given = tailored_revision(project, series, 'Spec')
    assert given['outside_policy'] is None
    assert given['reasons']['outside_policy'] == f'no standing policy: Policy was {AGAIN}'


def test_the_second_signature_waits_for_the_policy_to_be_signed(project):  # noqa: F811
    older(project)
    series = series_of(project)
    (name, made, _), _ = tailored(project, policy='Policy')
    _issue(project, name, made)
    run(project, 'project.edit_series_test', series='Series', test='Spec', latest=True)
    for phase in ('before_measuring', 'tailored_setups'):
        with pytest.raises(ProtocolError, match=f'Policy was {AGAIN}'):
            sign(project, phase, policy='Policy')
    assert series.signatures == []
    project['Signed'] = policy_of(notches={'bands': [AGREED]})
    sign(project, 'before_measuring', policy='Signed')
    sign(project, 'tailored_setups')
    assert series.covered(project, 'Spec')


WAYS = ('A person signs the series before measuring (Sign Test Series, project.sign_test_series), or tailors '
        'the specification itself')


def older_series(p, name='Series'):
    """Put the series as one signed under the format before."""
    held = p[name].as_dict()
    for each in (held, *held['signatures']):
        each.pop('terms', None)
    for term in TERMS:
        held.pop(term)
    held['tests'] = [{key: test[key] for key in OLDER_KEYS} for test in held['tests']]
    p[name] = TestSeries.from_dict({**held, 'format': OLDER_FORMAT})
    return p


def two_drives_tested(**classes):
    """`on_two_drives`, its specification issued and tested by a series nobody signed, and the
    next revision open with the model attached."""
    p = on_two_drives(**classes)
    _issue(p, 'Record', 'Spec')
    series_of(p)
    run(p, 'project.edit_series_test', series='Series', test='Spec', control_law='average')
    run(p, 'project.start_derivation', environment='Life', event='Cruise', name='Next',
        revises='Record', steps_kept='all')
    return p


def test_an_agent_does_not_tailor_for_a_series_whose_first_signature_does_not_stand(
        project):  # noqa: F811
    series_of(project)
    names = list(project)
    said = refusal(tailored, project, 'Helper', policy='Policy')
    assert list(project) == names
    assert 'agent "Helper"' in said and WAYS in said
    assert 'Series, test Spec: its signature before measuring does not stand: it was never signed' \
        in said
    sign(project, 'before_measuring', policy='Policy')
    run(project, 'project.set_series_terms', series='Series', on_drifted='person')
    said = refusal(tailored, project, 'Helper', policy='Policy')
    assert 'Series, test Spec: its signature before measuring does not stand: its terms are not ' \
        'the ones signed before measuring' in said and WAYS in said
    sign(project, 'before_measuring', policy='Policy')
    (name, *_), _ = tailored(project, 'Helper', policy='Policy')
    assert 'no standing' not in step_of(project, name, ops.NOTCHES)['note']


def test_a_series_signed_under_an_earlier_format_says_so_to_an_agent(project):  # noqa: F811
    series_of(project)
    sign(project, 'before_measuring', policy='Policy')
    older_series(project)
    said = refusal(tailored, project, 'Helper', policy='Policy')
    assert f'Series, test Spec: its signature before measuring does not stand: it was {AGAIN}' \
        in said and 'never signed' not in said and WAYS in said


def test_each_series_and_test_in_the_way_is_named(project):  # noqa: F811
    series = series_of(project)
    run(project, 'project.add_series_test', series='Series', name='Spec Again',
        specification='Spec')
    project['Draft'] = TestSeries.from_dict(series.as_dict())
    said = refusal(tailored, project, 'Helper', policy='Policy')
    assert 'Series, tests Spec and Spec Again' in said and 'Draft, tests Spec and Spec Again' in said


@pytest.mark.parametrize('op', [ops.CONTROLS, ops.REFERENCE, ops.NOTCHES])
def test_a_draft_series_holds_an_agent_from_each_tailoring_step(op):
    p = two_drives_tested(feasibility={'gauges': ['101Z+', '111Z+']})
    before = p['Next'].steps
    given = {**NEXT, **({'cross': 'none'} if op == ops.REFERENCE else {})}
    said = refusal(run, p, op, 'Helper', **given)
    assert 'Series, test Spec' in said and WAYS in said and p['Next'].steps == before


def test_a_draft_series_holds_an_agent_from_attaching_a_measured_model():
    p = two_drives_tested()
    p['Bracket'].header['provenance']['source'] = HARDWARE
    assert p['Bracket'].source == HARDWARE
    before = p['Next'].steps
    said = refusal(run, p, ops.ATTACH, 'Helper', **NEXT)
    assert 'Series, test Spec' in said and 'never signed' in said and WAYS in said
    assert p['Next'].steps == before
    run(p, ops.ATTACH, **NEXT)
    sign(p, 'before_measuring', policy='Policy')
    run(p, ops.ATTACH, 'Helper', **NEXT)
    assert len(p['Next'].steps) == len(before) + 2


def test_a_draft_series_lets_an_agent_attach_a_model_that_is_a_prediction():
    p = two_drives_tested()
    assert p['Bracket'].source == SIM
    before = len(p['Next'].steps)
    run(p, ops.ATTACH, 'Helper', **NEXT)
    assert p['Next'].steps[before]['operation'] == ops.ATTACH


NOT_AGREED = 'the series Series is not signed (it was never signed), so nothing here is agreed'


def one_drive_tested(project):  # noqa: F811
    """The project, its specification tested by a series nobody signed, and the next revision open
    with the model attached."""
    series_of(project)
    run(project, 'project.start_derivation', environment='Life', event='Cruise', name='Next',
        revises='Record', steps_kept='all')
    run(project, ops.ATTACH, **NEXT)
    return project


@pytest.mark.parametrize('agent', ['Helper', None])
@pytest.mark.parametrize('op', [ops.FEASIBILITY, ops.RESPONSE])
def test_a_check_runs_under_a_draft_series_and_says_nothing_is_agreed(
        op, agent, project):  # noqa: F811
    p = one_drive_tested(project)
    before = len(p['Next'].steps)
    views = run(p, op, agent, **NEXT)
    step = p['Next'].steps[before]
    assert step['operation'] == op and NOT_AGREED in step['note']
    assert 'tailored with no' not in step['note']
    assert NOT_AGREED[1:] in str([row['value'] for view in views if view['view'] == 'reading'
                                  for row in view['rows'] if row['status'] == 'warn'])


def test_a_check_under_a_signed_series_says_nothing_of_it(project):  # noqa: F811
    p = one_drive_tested(project)
    sign(p, 'before_measuring', policy='Policy')
    for op in (ops.FEASIBILITY, ops.RESPONSE):
        assert 'agreed' not in str(run(p, op, 'Helper', **NEXT))
        assert 'agreed' not in p['Next'].steps[-1]['note']


def test_a_prediction_attached_under_a_draft_series_says_nothing_is_agreed():
    p = two_drives_tested()
    assert NOT_AGREED[1:] in str(run(p, ops.ATTACH, 'Helper', **NEXT))
    assert NOT_AGREED in p['Next'].steps[-1]['note']


def tailoring_operations():
    """Every operation the service offers that works on a derivation through an article model."""
    from hertzforge.service.server import OPERATIONS

    return [op for op in OPERATIONS
            if {'derivation', 'article_model'} <= {param.name for param in op.params}]


def test_every_tailoring_operation_is_a_change_or_a_check():
    assert {op.id for op in tailoring_operations()} == set(ops.ACTS)
    assert set(ops.ACTS.values()) == {ops.CHANGES, ops.CHECKS}
    assert {op for op, what in ops.ACTS.items() if what == ops.CHECKS} == {
        ops.FEASIBILITY, ops.RESPONSE}


def test_a_tailoring_operation_with_no_class_is_refused_and_not_let_through(monkeypatch):
    p = two_drives_tested()
    monkeypatch.delitem(ops.ACTS, ops.FEASIBILITY)
    with pytest.raises(KeyError):
        run(p, ops.FEASIBILITY, 'Helper', **NEXT)


def test_the_document_lists_each_tailoring_operation_under_its_class():
    text = (Path(__file__).parents[2] / 'docs' / 'series-files.md').read_text(encoding='utf-8')
    section = text[text.index('## What an Agent May Do Before the Series Is Signed'):]
    rows = {line.split('|')[1].strip().strip('`'): line.split('|')[3].strip()
            for line in section.split('\n## ')[0].splitlines() if line.startswith('| `')}
    assert rows == {op: 'Change' if what == ops.CHANGES else 'Check'
                    for op, what in ops.ACTS.items()}


def test_a_draft_series_leaves_an_agent_its_other_work_on_the_event(project):  # noqa: F811
    series_of(project)
    run(project, 'project.start_derivation', 'Helper', environment='Life', event='Cruise',
        name='Next', revises='Record', steps_kept='none')
    run(project, 'project.derive_specification', 'Helper', source='Flight 1', more='Flight 2',
        derivation='Next')
    made = project['Next'].steps[-1]['produced'][-1]['name']
    run(project, 'project.scale_specification', 'Helper', specification=made, decibels=1.0,
        derivation='Next')
    assert len(project['Next'].steps) == 2


def test_a_test_taken_out_leaves_an_agent_nothing_to_tailor(project):  # noqa: F811
    """What no signed series holds, a person tailors."""
    series_of(project)
    refusal(tailored, project, 'Helper', policy='Policy')
    run(project, 'project.remove_series_test', series='Series', test='Spec')
    said = refusal(tailored, project, 'Helper', policy='Policy')
    assert 'no signed test series holds this specification. A person signs' in said
    assert tailored(project, policy='Policy')[0]


def test_a_series_of_another_event_holds_nobody_back(project):  # noqa: F811
    """One that is signed holds this specification, and a draft tests another."""
    series_of(project)
    sign(project, 'before_measuring', policy='Policy')
    run(project, 'project.new_test_series', environment='Life', name='Draft')
    project['Draft'].tests[0].update(event='Another', specification={
        **project['Draft'].tests[0]['specification'], 'object': 'Other', 'sha256': '0' * 64})
    assert tailored(project, 'Helper', policy='Policy')[0]


# ---- what a person takes from a policy that does not stand is the person's own choice ----------


def copied(p):
    """How a step says where a person's choice was copied from."""
    return {'name': 'Policy', 'sha256': p['Policy'].sha256,
            'signature': f'did not stand: {AGAIN}'}


def words(p, what):
    return (f'{what}: chosen by a person, copied from Policy, a policy '
            'whose signature did not stand')


def only_said_not_to_stand(step):
    """Whether all a step has under the policy's name is that its signature does not stand."""
    return [set(entry) for entry in step['quality'] if entry['record'] == 'Policy'] == [
        {'record', 'no_standing_policy'}]


def with_limit_channel(p):
    p['Policy'] = policy_of(notches={'bands': [AGREED]})
    return older(p)


def test_limit_channels_copied_from_a_policy_that_does_not_stand_are_the_persons(
        project):  # noqa: F811
    with_limit_channel(project)
    (name, *_), _ = tailored(project, policy='Policy')
    step = step_of(project, name, ops.NOTCHES)
    (entry,) = [each for each in step['quality'] if 'limit_channels' in each]
    assert entry['record'] == 'Spec' and entry['chosen'] == {'limit_channels': {'by': 'person'}}
    assert entry['copied_from'] == copied(project) and only_said_not_to_stand(step)
    assert words(project, f'limit channels {AGREED["limit_channel"]}') in step['note']
    assert 'the policy names' not in str(step)


def test_a_limit_channel_that_enforces_nothing_is_not_said_to_be_the_policys(
        project):  # noqa: F811
    with_limit_channel(project)
    (name, *_), _ = tailored(project, policy='Policy', limits='')
    note = step_of(project, name, ops.NOTCHES)['note']
    assert 'it enforces nothing' in note and 'the policy names' not in note


def test_gauges_copied_from_a_policy_that_does_not_stand_are_the_persons():
    p = older(on_two_drives(feasibility={'gauges': ['101Z+']}))
    run(p, ops.CONTROLS, **GIVEN)
    step = step_of(p, 'Record', ops.CONTROLS)
    assert step['params']['controls'] == '101Z+' and step['chosen']['controls'] == {'by': 'person'}
    (entry,) = [each for each in step['quality'] if 'controls' in each]
    assert entry['copied_from'] == copied(p) and only_said_not_to_stand(step)
    assert words(p, 'gauges 101Z+') in step['note']


def test_gauges_a_person_types_were_copied_from_nothing():
    p = older(on_two_drives(feasibility={'gauges': ['101Z+']}))
    run(p, ops.CONTROLS, controls='111Z+', **GIVEN)
    step = step_of(p, 'Record', ops.CONTROLS)
    assert 'copied' not in step['note'] and 'copied_from' not in str(step['quality'])
    assert step['chosen']['controls'] == {'by': 'person'}


def test_a_policy_that_stands_is_still_what_its_gauges_and_channels_come_from(
        project):  # noqa: F811
    project['Policy'] = policy_of(notches={'bands': [AGREED]})
    (name, *_), _ = tailored(project, policy='Policy')
    step = step_of(project, name, ops.NOTCHES)
    (entry,) = [each for each in step['quality'] if 'limit_channels' in each]
    assert set(entry) == {'record', 'limit_channels'} and entry['record'] == 'Policy'
    p = on_two_drives(feasibility={'gauges': ['101Z+']})
    run(p, ops.CONTROLS, **GIVEN)
    step = step_of(p, 'Record', ops.CONTROLS)
    assert step['chosen']['controls'] == {'by': 'default'} and 'copied' not in step['note']


def test_gauges_to_match_copied_from_a_policy_that_does_not_stand_are_the_persons():
    p = older(with_field_response(up=60.0, down=60.0))
    run(p, ops.LEVELS, **RESHAPE)
    step = step_of(p, RESHAPE['derivation'], ops.LEVELS)
    (entry,) = [each for each in step['quality'] if 'matched' in each]
    assert entry['chosen'] == {'matched': {'by': 'person'}}
    assert entry['copied_from'] == copied(p) and only_said_not_to_stand(step)
    assert words(p, f'gauges {", ".join(entry["matched"])}') in step['note']


def test_the_report_and_the_contract_say_whose_choice_it_was(project):  # noqa: F811
    with_limit_channel(project)
    (name, made, _), _ = tailored(project, policy='Policy')
    series_of(project)
    _issue(project, name, made)
    run(project, 'project.edit_series_test', series='Series', test='Spec', latest=True)
    text = '\n'.join(each['text'] for each in derivation_blocks(project)
                     if each['kind'] == 'text')
    steps = [part for part in text.split('### ') if part.startswith('What Each Step Did')][-1]
    # a step that says much is a line and a list under it
    (notching,) = [part for part in re.split(r'\n(?=(?:- )?Step \d)', steps)
                   if 'Notch at Resonances' in part.split('\n')[0]]
    assert words(project, f'Limit channels {AGREED["limit_channel"]}') in notching
    assert f'Tailored with no standing policy: Policy was {AGAIN.partition("; ")[0]}' in notching
    (attaching,) = [part for part in re.split(r'\n(?=(?:- )?Step \d)', steps)
                    if 'Attach Article Model' in part.split('\n')[0]]
    assert f'no standing policy: Policy was {AGAIN}' in attaching
    assert 'inside the policy' not in text and 'the policy names' not in text
    given = tailored_revision(project, project['Series'], 'Spec')
    (channel,) = [each for each in given['declared_changes'] if each['db'] is None]
    assert words(project, f'limit channels {AGREED["limit_channel"]}') in channel['reason']
    assert given['outside_policy'] is None
    assert given['reasons']['outside_policy'] == f'no standing policy: Policy was {AGAIN}'
    stages = str(run(project, 'project.derivation_stages', derivation=name))
    assert ', inside ' not in stages and 'the policy names' not in stages


def test_what_was_copied_is_worked_out_the_same_in_a_replay(project):  # noqa: F811
    with_limit_channel(project)
    (name, *_), _ = tailored(project, policy='Policy')
    assert replay(project, project[name])['matches']
    p = older(on_two_drives(feasibility={'gauges': ['101Z+']}))
    run(p, ops.CONTROLS, **GIVEN)
    run(p, ops.FEASIBILITY, **GIVEN)
    assert replay(p, p['Record'])['matches']
