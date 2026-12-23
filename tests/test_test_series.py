"""A test series: made from what is issued, complete only when somebody has said everything."""

from __future__ import annotations

import json

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import article_model as am
from hertzforge.core import test_series as ts
from hertzforge.core.data import SIM, Specification
from hertzforge.core.test_series import TestSeries


def spec(level=1.0, dofs=('1Z+',)):
    made = Specification([20.0, 2000.0], [[level, level]] * len(dofs), list(dofs),
                         ordinate_dim='acceleration**2/frequency')
    made.source = SIM
    return made


def issue(p, name, event, revises=None):
    record = p.start_derivation('Life', event, revises=revises)
    p.append_step(record, 'combine', 'by hand', {}, {}, [], [name])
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
                      pass_conditions=['No crack', ' '], article_model='Bracket') == 'Cruise Level'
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
        'how its controls are made one level']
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
