"""What a runner is given of a tailored test: every key, for each class of tailoring."""

from __future__ import annotations

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core.environment import content_hash
from hertzforge.core.series_setup import setup_of
from hertzforge.core.tailoring_policy import TailoringPolicy
from hertzforge.recipes.checks import OPERATIONS
from hertzforge.recipes.data import ProjectData
from hertzforge.service import ops_specify_tailor as ops
from hertzforge.service import tailored_revision as service
from hertzforge.service.tailored_revision import CHANGE, KEYS, tailored_revision

from .test_environment_ops import run
from .test_specify_tailor import (
    AGREED,
    CONTROL,
    RESHAPE,
    WATCHED,
    article,
    cache,  # noqa: F401
    on_two_drives,
    policy_of,
    step_of,
    tailored,
    with_field_response,
)
from .test_specify_tailor import issued as issued_project

GIVEN = {'derivation': 'Record', 'article_model': 'Bracket', 'policy': 'Policy',
         'specification': 'Spec'}
WIDE = {'low': 10.0, 'high': 2000.0, 'coherence': [0.0, 1.0], 'phase_deg': [-180.0, 180.0]}


def in_a_series(p, record, made, **said):
    """Issue a revision and give it a test; `(series, test name)`."""
    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, derivation=record, by='A. Person', specification=made)
    run(p, 'project.new_test_series', environment='Life', name='Series')
    series = p['Series']
    (test,) = series.tests
    if said:
        run(p, 'project.edit_series_test', series='Series', test=test['name'], **said)
    return series, test['name']


def feasibility():
    p = on_two_drives(feasibility={'gauges': [CONTROL]})
    run(p, ops.CONTROLS, **GIVEN)
    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, derivation='Record', by='A. Person', specification='Spec')
    run(p, 'project.new_test_series', environment='Life', name='Series')
    return p, p['Series'], p['Series'].tests[0]['name']


def notches():
    p = issued_project()
    p['Policy'] = policy_of(notches={'bands': [{**AGREED, 'limit_channel': WATCHED}]})
    (name, made, _), _ = tailored(p, policy='Policy')
    return p, *in_a_series(p, name, made, module='random')


def reference():
    p = on_two_drives(reference={'bands': [WIDE]})
    run(p, ops.REFERENCE, name='Filled', cross='minimum_drive', **GIVEN)
    return p, *in_a_series(p, 'Record', 'Filled', module='mimo_random', control_law='Average')


def reshape():
    p = with_field_response(up=60.0, down=60.0)
    run(p, ops.LEVELS, **RESHAPE)
    return p, *in_a_series(p, 'Next', 'Matched', module='random')


@pytest.mark.parametrize('of, null', [
    (feasibility, {'issued', 'control_law', 'setup'}), (notches, {'control_law'}),
    (reference, {'issued'}), (reshape, {'control_law'})])
def test_every_key_is_given_for_each_class_and_what_is_null_says_why(of, null):
    p, series, name = of()
    contract = tailored_revision(p, series, name)
    reasons = contract['reasons']
    test = series.test(name)
    assert tuple(contract) == (*KEYS, 'reasons') == (
        'revision', 'issued', 'specification_sha256', 'derivation_sha256', 'article_model',
        'controls', 'control_law', 'declared_changes', 'outside_policy', 'setup', 'reasons')
    assert {key for key in KEYS if contract[key] is None} == null == set(reasons)
    assert all(isinstance(each, str) and each.strip() for each in reasons.values())
    assert contract['revision'] == test['specification']['revision']
    assert contract['specification_sha256'] == content_hash(p[test['specification']['object']])
    assert contract['derivation_sha256'] == p[test['derivation']['name']].sha256
    assert contract['article_model'] == {'name': 'Bracket', 'model_hash': p['Bracket'].model_hash,
                                         'level': 1}
    if 'issued' not in null:
        assert contract['issued'] == content_hash(p['Spec']) != contract['specification_sha256']
    mine = [each for each in contract['declared_changes'] if each['class'] == of.__name__]
    assert mine and all(tuple(each) == CHANGE and each['reason'] for each in mine)
    # only the choice of controls has no band, since it changes no level
    assert all((each['low'] is None) == (of is feasibility) for each in mine)
    assert contract['outside_policy'] == []
    if contract['setup'] is not None:
        assert contract['setup'] == setup_of(p, test['specification']['object'], test['module'])
        assert contract['setup']['sets']


def test_a_null_with_no_reason_is_not_given(monkeypatch):
    p, series, name = notches()
    monkeypatch.setattr(service, 'outside_policy', lambda *_args: (None, ' '))
    with pytest.raises(RuntimeError, match='outside_policy is null and nothing says why'):
        tailored_revision(p, series, name)


def test_a_change_has_its_band_and_its_db():
    p, series, name = notches()
    changes = tailored_revision(p, series, name)['declared_changes']
    notch, channel = changes
    depth = step_of(p, series.test(name)['derivation']['name'], ops.NOTCHES)
    assert channel['gauge'] == WATCHED and channel['db'] is None and 'enforces' in channel['reason']
    spec, made = p['Spec'], p[series.test(name)['specification']['object']]
    f = np.asarray(made.abscissa)
    here = (f > notch['low']) & (f < notch['high'])
    lowest = 10 * np.log10(np.min(np.abs(np.asarray(made.ordinate)[0][here]))
                           / np.max(np.abs(np.asarray(spec.ordinate)[0])))
    assert notch['db'] == pytest.approx(lowest, abs=0.1) and notch['db'] < -1.0, depth['note']
    p, series, name = reshape()
    changes = tailored_revision(p, series, name)['declared_changes']
    held = next(entry for entry in step_of(p, 'Next', ops.LEVELS)['quality'] if 'up_db' in entry)
    up = max((each['db'] for each in changes), default=0.0)
    down = min((each['db'] for each in changes), default=0.0)
    assert max(up, 0.0) == pytest.approx(held['up_db'], abs=0.011)
    assert -min(down, 0.0) == pytest.approx(held['down_db'], abs=0.011)


def test_what_is_outside_the_policy_is_what_the_recipe_reports():
    p = issued_project()
    p['Policy'] = TailoringPolicy('A. Person', 1.0, 1.0, 1)
    (name, made, _), _ = tailored(p, policy='Policy')
    run(p, 'project.accept_derivation_finding', **accepting(p, name))
    series, test = in_a_series(p, name, made)
    rows = OPERATIONS['tailoring_in_policy'](
        ProjectData(None, p, ''), {'derivation': name}, {}).rows
    (reported,) = [row.data['why'] for row in rows if row.group == 'tailoring']
    assert reported and tailored_revision(p, series, test)['outside_policy'] == [
        {'class': 'notches', 'from': 'recipe', 'reason': each} for each in reported]


def test_what_another_class_found_outside_the_policy_names_the_class_and_the_finding():
    p = on_two_drives(reference={'bands': [{**WIDE, 'low': 500.0}]})
    run(p, ops.REFERENCE, name='Filled', cross='minimum_drive', **GIVEN)
    run(p, 'project.accept_derivation_finding', **accepting(p, 'Record'))
    series, test = in_a_series(p, 'Record', 'Filled', module='mimo_random', control_law='Average')
    (found,) = [finding['effect'] for entry in step_of(p, 'Record', ops.REFERENCE)['quality']
                for finding in entry.get('findings', ()) if finding['kind'] == 'outside_policy']
    contract = tailored_revision(p, series, test)
    assert contract['outside_policy'] == [
        {'class': 'reference', 'from': 'finding', 'reason': found}]
    assert 'outside_policy' not in contract['reasons']


def accepting(p, name):
    from hertzforge.core.derivation import open_findings

    (held,) = [each for each in open_findings(p, p[name], p['Life'], p['Life'].events[0])
               if each.severity == 'blocks' and each.kind != 'no_check']
    return {'derivation': name, 'finding': held.finding, 'by': 'A. Person',
            'text': 'Agreed with its owner'}


def test_no_policy_or_a_changed_input_is_null_and_not_an_empty_list():
    p = issued_project()
    (name, made, _), _ = tailored(p)
    series, test = in_a_series(p, name, made)
    contract = tailored_revision(p, series, test)
    reasons = contract['reasons']
    assert contract['outside_policy'] is None and reasons['outside_policy'] == 'no policy named'
    assert contract['setup'] is None and 'which module' in reasons['setup']
    p, series, test = notches()
    p['Bracket'] = article(gain=25.0)
    contract = tailored_revision(p, series, test)
    reasons = contract['reasons']
    assert contract['outside_policy'] is None and 'changed since' in reasons['outside_policy']
    assert contract['article_model'] is None
    (change,) = contract['declared_changes']
    assert change['class'] == 'notches' and change['low'] is None
    assert 'cannot be worked out again' in change['reason']


def test_a_specification_not_tailored_has_no_such_contract():
    p = issued_project()
    run(p, 'project.new_test_series', environment='Life', name='Series')
    with pytest.raises(ValueError, match='nothing was tailored'):
        tailored_revision(p, p['Series'], p['Series'].tests[0]['name'])


def test_a_share_of_a_limit_over_the_policys_is_named_as_feasibility():
    p = issued_project()
    p['Policy'] = policy_of(notches={'bands': [{**AGREED, 'limit_channel': WATCHED}]},
                            feasibility={'gauges': [CONTROL], 'drive_share': 0.01})
    (name, made, _), _ = tailored(p, policy='Policy')
    said = [finding['effect'] for step in p[name].steps if step['operation'] == ops.FEASIBILITY
            for entry in step['quality'] for finding in entry.get('findings', ())
            if finding['kind'] == 'outside_policy']
    assert said
    run(p, 'project.accept_derivation_finding', **accepting(p, name))
    series, test = in_a_series(p, name, made, module='random')
    assert tailored_revision(p, series, test)['outside_policy'] == [
        {'class': 'feasibility', 'from': 'finding', 'reason': each} for each in said]
