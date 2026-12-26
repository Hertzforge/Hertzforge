"""A test series: made from what is issued, complete only when somebody has said everything."""

from __future__ import annotations

import json

import numpy as np
import pytest
from issue_checks import accept_no_check
from model_refresh import refresh_of

from hertzforge import Project
from hertzforge.core import article_model as am
from hertzforge.core import test_series as ts
from hertzforge.core.data import SIM, Specification
from hertzforge.core.series_envelope import needs, outside
from hertzforge.core.tailoring_policy import TailoringPolicy
from hertzforge.core.test_series import TestSeries


def spec(level=1.0, dofs=('1Z+',)):
    made = Specification([20.0, 2000.0], [[level, level]] * len(dofs), list(dofs),
                         ordinate_dim='acceleration**2/frequency')
    made.source = SIM
    return made


def issue(p, name, event, revises=None):
    record = p.start_derivation('Life', event, revises=revises)
    p.append_step(record, 'combine', 'by hand', {}, {}, [], [name])
    accept_no_check(p)
    p.issue_derivation(record, 'A. Person')
    return record


@pytest.fixture
def project():
    p = Project('Series')
    p.new_environment('Life')
    for event, seconds in (('Cruise', 60.0), ('Landing', 5.0)):
        p['Life'].add_event(event, 'random', seconds, 10)
    p.add('Cruise Level', spec())
    p.add('Landing Level', spec(2.0, ('1Z+', '2Z+')))
    p.add('Loose', spec())
    p.record = issue(p, 'Cruise Level', 'Cruise')
    issue(p, 'Landing Level', 'Landing')
    f = np.arange(10.0, 101.0)
    p.add('Bracket', am.simulated(
        f, np.ones((f.size, 1, 1)), [{'node': '1', 'direction': 'Z+', 'role': 'control'}],
        [{'node': '9', 'direction': 'Z+'}]))
    return p


def test_a_test_says_what_it_runs_and_what_is_missing(project):
    series = TestSeries('Life', 'Qualification')
    assert series.add(project, 'Cruise Level', axis='Vertical', levels=[(-6, 60), (0, 600)],
                      pass_conditions=['No crack', ' '], article_model='Bracket',
                      module='random') == 'Cruise Level'
    test = series.test('Cruise Level')
    assert set(test) == set(ts.KEYS)
    listed = project['Life'].specifications[0]['revisions'][-1]
    assert test['specification'] == {'name': 'Cruise Level', 'object': 'Cruise Level',
                                     'revision': listed['revision'], 'sha256': listed['sha256']}
    assert test['derivation'] == {'name': listed['record'], 'sha256': listed['record_sha256']}
    assert test['levels'] == [{'db': -6.0, 'duration_s': 60.0}, {'db': 0.0, 'duration_s': 600.0}]
    assert test['required_s'] == 600.0 and test['source'] == SIM and test['controls'] == ['1Z+']
    assert test['pass_conditions'] == ['No crack'] and series.missing('Cruise Level') == []
    assert test['article_model'] == {'name': 'Bracket', 'level': 1,
                                     'model_hash': project['Bracket'].model_hash}
    series.add(project, 'Landing Level')
    assert series.missing('Landing Level') == [
        'the axis or configuration', 'the levels and how long at each', 'the pass conditions',
        'how its controls are made one level', 'the module that runs it']
    assert series.describe() == '2 tests, 1 not complete'


def test_only_an_issued_specification_as_it_was_issued(project):
    series = TestSeries('Life')
    with pytest.raises(ValueError, match='is not issued'):
        series.add(project, 'Loose')
    with pytest.raises(ValueError, match='no article model'):
        series.add(project, 'Cruise Level', article_model='Loose')
    with pytest.raises(ValueError, match='no environment'):
        TestSeries('Nothing').add(project, 'Cruise Level')
    project['Cruise Level'].ordinate = np.asarray(project['Cruise Level'].ordinate) * 2
    with pytest.raises(ValueError, match='not as it was issued'):
        series.add(project, 'Cruise Level')
    assert series.tests == []


def test_what_was_said_is_changed_and_put_in_order(project):
    series = TestSeries('Life')
    series.add(project, 'Cruise Level')
    series.add(project, 'Landing Level')
    assert series.add(project, 'Cruise Level') == 'Cruise Level (2)'
    series.edit('Cruise Level (2)', new_name='Again', before='Cruise Level', note='First')
    assert [t['name'] for t in series.tests] == ['Again', 'Cruise Level', 'Landing Level']
    before = series.as_dict()
    for given, why in (({'levels': [(1, 60)]}, 'at or under'), ({'levels': [(0, 0)]}, 'above zero'),
                       ({'new_name': 'Again'}, 'already'), ({'before': 'None'}, 'no test'),
                       ({'margin_db': 3}, 'does not take')):
        with pytest.raises(ValueError, match=why):
            series.edit('Cruise Level', **{'note': 'x', **given})
        assert series.as_dict() == before, 'a refused change leaves nothing'
    series.remove('Again')
    assert len(series.tests) == 2


def test_it_says_what_changed_since_and_follows_a_rename(project):
    series = project['Series'] = TestSeries('Life')
    series.add(project, 'Cruise Level', article_model='Bracket')
    assert series.states(project) == {'Cruise Level': []}
    for old, new in (('Bracket', 'Article'), ('Cruise Level', 'Level'), ('Life', 'Carriage')):
        project.rename(old, new)
    assert series.environment == 'Carriage' and series.states(project) == {'Cruise Level': []}
    model = project['Article']
    model.set_ledger(am.checked_now(model, 'drifted'))
    assert series.states(project)['Cruise Level'] == ['its article model was drifted at check 2']
    project['Life'] = project['Carriage']
    project['Level'].ordinate = np.asarray(project['Level'].ordinate) * 2
    del project['Article']
    assert series.states(project)['Cruise Level'] == [
        'its specification changed', 'its article model is gone']


def test_a_later_revision_is_said(project):
    series = TestSeries('Life')
    series.add(project, 'Cruise Level')
    project.add('Cruise Level B', spec(0.9))
    issue(project, 'Cruise Level B', 'Cruise', revises=project.record)
    (said,) = series.states(project)['Cruise Level']
    assert said.startswith('revision ') and said.endswith('is issued')


def test_a_file_holds_all_of_it_and_one_that_does_not_is_refused(project, tmp_path):
    series = TestSeries('Life', 'Qualification', 'Notes')
    series.add(project, 'Cruise Level', levels=[(0, 600)])
    path = ts.write(series, tmp_path / 'series.json')
    assert ts.read(path) == series and ts.read(path).sha256 == series.sha256
    held = json.loads((tmp_path / 'series.json').read_text())
    for change, why in ((lambda h: h.update(format='x'), 'is not a'),
                        (lambda h: h.pop('environment'), 'lacks a part'),
                        (lambda h: h['tests'][0].pop('axis'), 'axis'),
                        (lambda h: h['tests'][0]['levels'][0].update(db=3), 'at or under'),
                        (lambda h: h['tests'].append(h['tests'][0]), 'one name')):
        broken = json.loads(json.dumps(held))
        change(broken)
        with pytest.raises(ValueError, match=why):
            TestSeries.from_dict(broken)
    (tmp_path / 'bad.json').write_text('{')
    with pytest.raises(ValueError, match='is not a test series'):
        ts.read(tmp_path / 'bad.json')


# ---- signing, and the envelope ---------------------------------------------------------------


def said(project, series):
    for test in series.tests:
        series.set_module(project, test['name'], 'random')
        series.edit(test['name'], axis='Vertical', levels=[(0, 60)], pass_conditions=['No crack'],
                    control_law='Average' if len(test['controls']) > 1 else '')


def whole(project, up=3.0):
    project['Policy'] = TailoringPolicy('A. Person', classes={'reshape': {
        'state': 'with_person', 'gauges': ['2Z+'], 'bands': [{'low': 100.0, 'high': 500.0, 'up_db': up, 'down_db': 6.0}]}})
    series = project['Series'] = TestSeries('Life', 'Qualification')
    series.add(project, 'Cruise Level')
    series.add(project, 'Landing Level')
    said(project, series)
    series.set_policy(project, 'Policy')
    return series


def retailored(project, level=0.9):
    """The next revision of the cruise specification, tailored and issued."""
    project.add('Cruise Level B', spec(level))
    record = project.start_derivation('Life', 'Cruise', revises=project.record, keep=1)
    held = project['Bracket']
    project.append_step(record, 'check_issue', 'project.attach_article_model', {}, {},
                        ['Bracket'], [], quality=[{'record': 'Bracket', 'model_hash': held.model_hash, 'level': 1,
                                  'check': 1}])
    project.append_step(record, 'check_issue', 'project.tailor_reference', {}, {}, [],
                        ['Cruise Level B'])
    accept_no_check(project)
    project.issue_derivation(record, 'A. Person', 'Cruise Level B')
    return record


def test_a_series_is_signed_before_measuring_and_again_on_the_exact_setups(project, tmp_path):
    series = whole(project)
    with pytest.raises(ValueError, match='not signed before measuring'):
        series.sign(project, 'tailored_setups', 'A. Person')
    with pytest.raises(ValueError, match='names the person'):
        series.sign(project, 'before_measuring', ' ')
    series.sign(project, 'before_measuring', 'A. Person', 'Agreed')
    first = series.signed('before_measuring')
    assert first['by'] == 'A. Person' and first['policy'] == project['Policy'].sha256
    assert [each['specification'] for each in first['tests']] == [
        test['specification']['sha256'] for test in series.tests]
    assert not series.covered(project, 'Cruise Level'), 'the first signature covers no setup'
    retailored(project)
    series.renew(project, 'Cruise Level')
    series.sign(project, 'tailored_setups', 'B. Person')
    assert series.covered(project, 'Cruise Level') and series.covered(project, 'Landing Level')
    assert ts.read(ts.write(series, tmp_path / 's.json', project)) == series
    assert series.signed('before_measuring') == first, 'the first stands beside the second'


def under(project, two_people):
    """A series under a policy that says who gives its two signatures; None is one that does not."""
    series = whole(project)
    project['Policy'] = TailoringPolicy.from_dict(
        {**project['Policy'].as_dict(), **({} if two_people is None else
                                           {'two_people': two_people})})
    series.set_policy(project, 'Policy')
    return series


@pytest.mark.parametrize('said', ['required', None])
def test_a_policy_that_requires_two_people_takes_no_second_signature_under_the_first_name(
        project, said):
    series = under(project, said)
    series.sign(project, 'before_measuring', 'A. Person')
    for name in ('A. Person', ' a.  PERSON ', 'A. Per\u200bson'):
        with pytest.raises(ValueError, match='Policy asks for two people'):
            series.sign(project, 'tailored_setups', name)
    assert series.signed('tailored_setups') is None
    series.sign(project, 'tailored_setups', 'B. Person')
    assert series.covered(project, 'Cruise Level') and not series.one_signer()
    # nor is the first given again by who gave the second, while that one stands
    with pytest.raises(ValueError, match='B. Person gave its other signature'):
        series.sign(project, 'before_measuring', 'B. Person')
    series.edit('Cruise Level', axis='Lateral')
    series.sign(project, 'before_measuring', 'B. Person')
    with pytest.raises(ValueError, match='asks for two people'):
        series.sign(project, 'tailored_setups', 'B. Person')
    series.sign(project, 'tailored_setups', 'A. Person')


def test_one_person_gives_both_signatures_where_the_policy_says_that_one_may(project):
    series = under(project, 'not_required')
    for phase in ts.PHASES:
        assert not series.one_signer()
        series.sign(project, phase, 'A. Person')
    assert series.covered(project, 'Cruise Level') and series.one_signer()
    assert series.one_name(project) == '' and series.not_standing(project) == []


def under_one_name(series, by=' a.  PERSON '):
    """A signed series as a file may have it: its second signature under the name of the first."""
    held = series.as_dict()
    held['signatures'][-1]['by'] = by
    return TestSeries.from_dict(held)


@pytest.mark.parametrize('said', ['required', None])
def test_a_series_from_a_file_signed_twice_by_one_name_is_not_signed(project, said):
    series = under(project, said)
    series.sign(project, 'before_measuring', 'A. Person')
    series.sign(project, 'tailored_setups', 'B. Person')
    held = under_one_name(series)
    assert held.changed_since() == [] and held.changed_since('tailored_setups') == []
    for phase in ts.PHASES:
        (why,) = held.not_standing(project, phase)
        assert 'second signature is under the name of its first, A. Person' in why
        assert 'its policy asks for two people' in why
    assert not held.covered(project, 'Cruise Level') and series.covered(project, 'Cruise Level')
    # another person gives the second, and it is
    held.sign(project, 'tailored_setups', 'B. Person')
    assert held.not_standing(project) == [] and held.covered(project, 'Cruise Level')


def test_one_name_twice_counts_only_beside_the_standing_policy_that_allows_it(project):
    series = under(project, 'not_required')
    for phase in ts.PHASES:
        series.sign(project, phase, 'A. Person')
    assert series.covered(project, 'Cruise Level')
    without = {name: each for name, each in project.items() if name != 'Policy'}
    assert 'is not in the project' in series.one_name(without)
    assert not series.covered(without, 'Cruise Level')
    other = {**without, 'Policy': TailoringPolicy('A. Person', two_people='not_required')}
    assert 'is not in the project' in series.one_name(other), 'another policy says it'


def test_a_revision_tailored_after_the_second_signature_is_not_covered(project):
    series = whole(project)
    series.sign(project, 'before_measuring', 'A. Person')
    series.sign(project, 'tailored_setups', 'B. Person')
    assert series.covered(project, 'Cruise Level')
    retailored(project)
    series.renew(project, 'Cruise Level')
    assert not series.covered(project, 'Cruise Level') and series.covered(project, 'Landing Level')
    series.sign(project, 'tailored_setups', 'B. Person')
    assert series.covered(project, 'Cruise Level')


@pytest.mark.parametrize('change', [{'control_law': 'Highest'}, {'levels': [(0, 30)]},
                                    {'pass_conditions': ['None']}])
def test_what_a_person_said_of_a_test_is_not_changed_between_the_signatures(project, change):
    series = whole(project)
    series.sign(project, 'before_measuring', 'A. Person')
    series.edit('Landing Level', **change)
    with pytest.raises(ValueError, match='tailoring does not change it'):
        series.sign(project, 'tailored_setups', 'B. Person')


def test_another_policy_after_the_first_signature_is_not_the_one_signed(project):
    series = whole(project)
    series.sign(project, 'before_measuring', 'A. Person')
    project['Other'] = TailoringPolicy('B. Person')
    series.set_policy(project, 'Other')
    with pytest.raises(ValueError, match='policy is not the one signed'):
        series.sign(project, 'tailored_setups', 'B. Person')
    project['Other'] = TailoringPolicy('C. Person')
    with pytest.raises(ValueError, match='not the policy the series was given'):
        series.sign(project, 'before_measuring', 'A. Person')


def test_the_envelope_is_the_highest_raised_by_what_the_policy_allows(project):
    series = whole(project)
    series.set_envelope(project)
    held = series.envelope
    f = np.array(held['frequency'])
    at = {(each['dof'], each['role']): np.array(each['density']) for each in held['gauges']}
    assert set(at) == {('1Z+', 'control'), ('2Z+', 'control')}
    inside = (f >= 100.0) & (f <= 500.0)
    np.testing.assert_allclose(at['1Z+', 'control'], np.where(inside, 2 * 10 ** 0.3, 2.0))
    assert held['policy'] == project['Policy'].sha256 and len(held['revisions']) == 2
    assert outside(held, spec(2.0)) == []
    (over,) = outside(held, spec(2.1))
    assert 'over the envelope' in over and '0.21 dB' in over
    assert outside(held, spec(1.0, ('7Z+',))) == ['the envelope has no level at 7Z+']


def test_a_revision_over_the_envelope_is_not_signed(project):
    series = whole(project)
    series.set_envelope(project)
    series.sign(project, 'before_measuring', 'A. Person')
    retailored(project, 2.5)
    series.renew(project, 'Cruise Level')
    with pytest.raises(ValueError, match='over the envelope'):
        series.sign(project, 'tailored_setups', 'B. Person')


def test_a_series_with_none_of_it_is_written_as_before(project):
    series = TestSeries('Life', 'Qualification')
    series.add(project, 'Cruise Level')
    assert set(series.as_dict()) == {'format', 'environment', 'title', 'notes', 'created',
                                     'software', 'tests', 'on_drifted', 'on_compared', 'run_by'}
    assert series.as_dict()['format'] == 'hertzforge-test-series/2'
    assert TestSeries.from_dict(series.as_dict()) == series


def test_what_measuring_needs_is_the_highest_asked_with_nothing_added(project):
    series = whole(project)
    held = needs(series, project)
    top = {each['dof']: max(each['density']) for each in held['highest']['gauges']}
    assert top == {'1Z+': 2.0, '2Z+': 2.0}, 'not raised by the policy'
    assert held['roles'] == [
        {'dof': '1Z+', 'node': 1, 'direction': 'Z+', 'role': 'control'},
        {'dof': '2Z+', 'node': 2, 'direction': 'Z+', 'role': 'control'}]
    assert held['policy'] == project['Policy'].as_dict() and held['series'] == series.sha256
    assert [each['counted_with'] for each in held['exposure']] == [None, None]
    json.dumps(held)


def test_a_model_since_refreshed_is_said_of_a_test(project):
    series = TestSeries('Life')
    series.add(project, 'Cruise Level', article_model='Bracket')
    f = np.arange(10.0, 101.0)
    project.add('Refreshed', am.simulated(
        f, 2 * np.ones((f.size, 1, 1)), [{'node': '1', 'direction': 'Z+', 'role': 'control'}],
        [{'node': '9', 'direction': 'Z+'}], parent=project['Bracket'].model_hash))
    assert series.states(project)['Cruise Level'] == [
        'its article model is superseded by Refreshed']


def test_a_refresh_leaves_a_test_as_it_is_and_no_test_names_one(project):
    series = TestSeries('Life')
    series.add(project, 'Cruise Level', article_model='Bracket')
    f = np.arange(10.0, 101.0)
    project.add('After Run 3', refresh_of(project['Bracket'], am.simulated(
        f, 1.05 * np.ones((f.size, 1, 1)), [{'node': '1', 'direction': 'Z+', 'role': 'control'}],
        [{'node': '9', 'direction': 'Z+'}])))
    assert series.states(project)['Cruise Level'] == []
    with pytest.raises(ValueError, match='After Run 3 is a refresh of Bracket'):
        series.add(project, 'Cruise Level', 'Again', article_model='After Run 3')
