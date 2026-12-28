"""Combining the sources of a random event, shaping a profile over the limit and adding a margin,
each a step of a derivation; and the edits in place that record themselves in one."""

from __future__ import annotations

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import field_limit as fl
from hertzforge.core import profile_shape as ps
from hertzforge.core.compliance import log_interpolate
from hertzforge.core.data import HARDWARE, SIM, Psd, Specification, Srs
from hertzforge.core.derivation import being_replayed, open_findings, replay
from hertzforge.core.environment import content_hash
from hertzforge.core.mission import MARGINS
from hertzforge.core.ranges import digits
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.wording import unmarked
from hertzforge.service import acting, agent_levels, projects
from hertzforge.service import ops_specify_random as rnd
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from .conftest import wire_views
from .specify_requests import made_since

OPS = {op.id: op for op in OPERATIONS}
COMBINE, SHAPE, MARGIN = rnd.COMBINE, rnd.SHAPE, rnd.MARGIN
DERIVE = 'project.derive_specification'
LINES = np.geomspace(20.0, 2000.0, 40)


def spectra(level, label=HARDWARE, count=3, seed=0):
    """Records about one shape: a rise, a flat top and a fall, scattered by a decibel."""
    rng = np.random.default_rng(seed)
    shape = np.interp(np.log10(LINES), np.log10([20, 80, 350, 2000]), [-10.0, 0.0, 0.0, -12.0])
    db = shape + 10 * np.log10(level) + rng.normal(0.0, 1.0, (count, 1)) \
        + rng.normal(0.0, 0.3, (count, LINES.size))
    psd = Psd(LINES.copy(), 10 ** (db / 10), response_dof=['1Z+'] * count,
              ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    psd.source = label
    return psd


def run(project, op_id, agent=None, **given):
    op = OPS[op_id]
    values = op.resolve(given, objects={n: projects.kind_of(obj) for n, obj in project.items()})
    return acting.running_as(agent, op.run, project, values)


def make(project, op_id, agent=None, **given):
    """(the object an operation added, its views)."""
    before = dict(project)
    if OPS[op_id].commits:
        given = {'keep': True, **given}
    views = run(project, op_id, agent, **given)
    added = made_since(project, before)
    return (added.pop() if added else None), views


def written(frequencies, levels):
    """A specification at these levels."""
    return fl.fit_envelope(fl.field_limit(fl.gather(Psd(
        frequencies, np.asarray(levels)[None, :], response_dof=['1Z+'],
        ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')),
        'envelope'), 0.0, max_breakpoints=len(frequencies)).specification()


@pytest.fixture
def project():
    p = Project('Service')
    p.add('Flight 1', spectra(1.0, seed=1))
    p.add('Flight 2', spectra(2.0, seed=2))
    p.add('Model', spectra(1.5, SIM, count=2, seed=3))
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='Cruise', kind='random', duration_s=60.0)
    for source, kind in (('Flight 1', 'field'), ('Flight 2', 'lab')):
        run(p, 'project.add_environment_source', event='Cruise', source=source, source_class=kind)
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    return p


def combine(project, agent=None, more='Flight 2', **given):
    return make(project, COMBINE, agent, source='Flight 1', more=more,
                **{'derivation': 'Record', **given})


def shaped(project, agent=None, **given):
    limit, _ = combine(project)
    return make(project, SHAPE, agent, limit=limit, derivation='Record',
                **{'max_breakpoints': 12, **given})


def last(project):
    return project['Record'].steps[-1]


def kinds(step):
    return [f['kind'] for entry in step.get('quality', ()) for f in entry.get('findings', ())]


def words(views):
    return ' '.join(str(cell) for view in views for row in view.get('rows', ())
                    for cell in (row.values() if isinstance(row, dict) else row))


def replayed(project):
    return run(project, 'project.replay_derivation')[0]['rows'][0]['status'] == 'pass'


def direct(project, statistic, names=('Flight 1', 'Flight 2'), **given):
    pairs = [(project[n], k) for n in names for k in range(project[n].num_records)]
    return ps.sourced_limit(fl.gather(pairs), statistic,
                            sources=[n for n in names for _ in range(project[n].num_records)],
                            **given)


# ---- Combine --------------------------------------------------------------------------------


@pytest.mark.parametrize(('given', 'core'), [
    ({}, ('tolerance', {'coverage': 0.95, 'confidence': 0.5})),
    ({'statistic': 'P99/90'}, ('tolerance', {'coverage': 0.99, 'confidence': 0.9})),
    ({'statistic': 'P99/50', 'sigma_db': 3.0},
     ('tolerance', {'coverage': 0.99, 'confidence': 0.5, 'sigma_db': 3.0})),
    ({'statistic': 'tolerance', 'coverage': 0.9, 'confidence': 0.75},
     ('tolerance', {'coverage': 0.9, 'confidence': 0.75})),
    ({'statistic': 'distribution_free', 'coverage': 0.8},
     ('distribution_free', {'coverage': 0.8, 'confidence': 0.5})),
    ({'statistic': 'envelope'}, ('envelope', {})),
    ({'statistic': 'mean_k', 'k': 1.5}, ('mean_k', {'k': 1.5}))])
def test_the_limit_is_the_mathematics_own(project, validate, given, core):
    added, views = combine(project, **given)
    wire_views(views, validate)
    limit = direct(project, core[0], **core[1])
    np.testing.assert_array_equal(project[added].abscissa, limit.frequencies)
    np.testing.assert_allclose(project[added].ordinate[0].real, limit.levels, rtol=1e-12)
    assert replayed(project)


def test_the_mean_plus_decibels(project):
    added, views = combine(project, statistic='mean_db', above_db=4.0)
    y = np.vstack([10 * np.log10(project[n].ordinate.real) for n in ('Flight 1', 'Flight 2')])
    np.testing.assert_allclose(10 * np.log10(project[added].ordinate[0].real), y.mean(0) + 4.0)
    assert "This project's own" in words(views)
    # one record has a mean too
    one, _ = combine(project, more='', records='1', statistic='mean_db', above_db=0.0)
    np.testing.assert_allclose(project[one].ordinate[0].real,
                               project['Flight 1'].ordinate[0].real)
    assert kinds(last(project)) == []


def test_a_combined_limit_is_a_step_that_says_what_it_rests_on(project):
    added, _ = combine(project, agent='helper', statistic='P99/90')
    step = last(project)
    assert (step['stage'], step['operation']) == ('combine', COMBINE)
    assert [(e['name'], e['param']) for e in step['reads']] == [
        ('Flight 1', 'source'), ('Flight 2', 'more')]
    assert [e['name'] for e in step['produced']] == [added]
    assert step['presets'][0] == {'name': 'P99/90', 'reference': 'SMC-S-016 (2014), B.1.1',
                                  'sets': {'coverage': 0.99, 'confidence': 0.9}}
    assert step['params']['coverage'] == 0.99
    assert step['chosen']['statistic'] == {'by': 'agent', 'name': 'helper'}
    assert step['chosen']['coverage'] == {'by': 'default'}
    assert 'different classes' in step['note'] and 'field, Flight 1; lab, Flight 2' in step['note']
    assert [e['class'] for e in step['quality'][:2]] == ['field', 'lab']


def test_a_named_statistic_says_when_another_pair_was_sent(project):
    _added, views = combine(project, statistic='P95/50', coverage=0.9)
    assert 'the ones given were not used' in words(views)
    assert last(project)['params']['coverage'] == 0.95
    _added, views = combine(project, statistic='envelope', sigma_db=2.0)
    assert 'was not used' in words(views)


def test_what_the_event_says_of_a_source_is_applied_and_recorded(project):
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='model', weight=0.5, uncertainty_db=3.0)
    added, views = combine(project, more='Flight 2\nModel')
    names = ('Flight 1', 'Flight 2', 'Model')
    limit = direct(project, 'tolerance', names, weight={'Model': 0.5}, adder_db={'Model': 3.0})
    np.testing.assert_allclose(project[added].ordinate[0].real, limit.levels, rtol=1e-12)
    step = last(project)
    assert step['params']['weights'] == 'Flight 1: 1.0\nFlight 2: 1.0\nModel: 0.5\n'
    assert step['params']['adders'] == 'Model: 3.0\n'
    assert [p['name'] for p in step['presets'][1:]] == [
        "Weight per source, this project's own", "Uncertainty per source, this project's own"]
    assert step['presets'][1]['reference'] == ''
    assert 'Weighted as the event states' in words(views)
    assert replayed(project)
    # a source taken out since changes nothing the step gives, and the replay says it was
    run(project, 'project.remove_environment_source', event='Cruise', name='Model')
    (again,) = replay(project, project['Record'])['steps']
    assert [each['verdict'] for each in again['produced']] == ['identical']
    assert again['status'] == 'differs' and 'Model is no longer a source of Cruise' in again['why']


def test_weights_and_adders_typed_go_before_the_events(project):
    limit, _ = combine(project, weights='Flight 1: 2; Flight 2: 1', adders='lab: 2; Flight 1: 1')
    want = direct(project, 'tolerance', weight={'Flight 1': 2.0},
                  adder_db={'Flight 1': 1.0, 'Flight 2': 2.0})
    np.testing.assert_allclose(project[limit].ordinate[0].real, want.levels, rtol=1e-12)
    assert 'as to every lab source' in last(project)['note']
    assert last(project)['chosen']['weights'] == {'by': 'person'}
    assert replayed(project)


@pytest.mark.parametrize(('given', 'said'), [
    ({'weights': 'Flight 9: 2'}, 'not one of the sources read'),
    ({'adders': 'table: 2'}, 'nor the class'),
    ({'weights': 'Flight 1'}, 'Name: number'),
    ({'weights': 'Flight 1: 1; Flight 1: 2'}, 'twice'),
    ({'weights': 'Flight 1: 0'}, 'positive'),
    ({'adders': 'Flight 1: -1'}, 'zero or more'),
    ({'weights': 'Flight 1: 2', 'statistic': 'envelope'}, 'no weight changes')])
def test_a_weight_or_an_adder_that_cannot_be_is_refused(project, given, said):
    with pytest.raises(ProtocolError, match=said):
        combine(project, **given)
    assert project['Record'].steps == []


def test_the_statements_of_a_steps_note_are_sentences_of_their_own(project):
    """What the limit says of itself has no stop at its end, and the next one ran on from it."""
    from hertzforge.service.ops_specify_random import sentences

    assert sentences(['the 0 Hz line is left out', '', 'Read as stated.', '3 dB added']) == \
        'The 0 Hz line is left out. Read as stated. 3 dB added.'
    for name in ('Flight 1', 'Flight 2'):
        project[name].abscissa[0] = 0.0
    combine(project, adders='Flight 1: 3')
    note = last(project)['note']
    assert 'level on log axes needs a positive frequency.' in note
    assert '. The 0 Hz line is left out' in note and '  ' not in note
    assert note.endswith('.')


def test_an_adder_never_lowers_the_limit(project):
    plain, _ = combine(project)
    for name in ('Flight 1', 'Flight 2'):
        raised, _ = combine(project, adders=f'{name}: 3')
        assert np.all(project[raised].ordinate.real >= project[plain].ordinate.real)


def test_too_few_records_are_a_finding(project):
    _added, views = combine(project, more='', records='1-2')
    assert kinds(last(project)) == ['few_records']
    assert '2 records, against 3' in words(views)
    # under a stated deviation two are enough, and three are without one
    combine(project, more='', records='1-2', sigma_db=3.0)
    assert kinds(last(project)) == []
    combine(project, more='')
    assert kinds(last(project)) == []
    # the largest record needs fourteen to stand at P95/50
    combine(project, statistic='envelope')
    (found,) = [f for e in last(project)['quality'] for f in e.get('findings', ())]
    assert (found['measured'], found['limit']) == (6.0, 14.0)
    # the weights leave fewer than there are
    combine(project, weights='Flight 1: 100; Flight 2: 1', more='Flight 2', records='1-2')
    assert kinds(last(project)) == ['few_records']


@pytest.mark.parametrize(('count', 'sigma_db', 'said'), [
    (14, 3.0, []), (15, 3.0, ['tolerance_interval_wanted']), (15, 0.0, [])])
def test_a_deviation_stated_for_many_records_is_noted(project, count, sigma_db, said):
    """SMC-S-016, B.1.1: an assumed deviation is for up to about 14 flights."""
    project.add('Many', spectra(1.0, count=count, seed=5))
    _added, views = make(project, COMBINE, source='Many', more='', derivation='Record',
                         statistic='P95/50', sigma_db=sigma_db)
    assert kinds(last(project)) == said
    if said:
        (found,) = findings_of(last(project), said[0])
        assert (found['severity'], found['measured'], found['limit']) == ('note', 15.0, 14.0)
        assert 'B.1.1' in found['effect'] and 'tolerance interval' in found['effect']
        assert 'leave the standard deviation at zero' in words(views)


def test_a_distribution_free_limit_short_of_records_holds_an_issue(project):
    limit = direct(project, 'distribution_free', coverage=0.8)
    terms = rnd.SourceTerms({}, {}, [], {})
    per_record = ['Flight 1'] * 3 + ['Flight 2'] * 3
    assert rnd.record_count(limit, terms, per_record, 0.8, 0.5)[2] == []
    (short,) = rnd.record_count(limit, terms, per_record, 0.95, 0.5)[2]
    assert (short.severity, short.measured, short.limit) == ('blocks', 6.0, 14.0)
    # the largest record on its own claims nothing of a population, so its count is looked at
    envelope = direct(project, 'envelope')
    (short,) = rnd.record_count(envelope, terms, per_record, 0.95, 0.5)[2]
    assert short.severity == 'look'
    with pytest.raises(ProtocolError, match='needs at least 14 records'):
        combine(project, statistic='distribution_free')


def test_a_simulated_source_marks_what_is_made_of_it(project):
    measured, _ = combine(project)
    assert project[measured].source == HARDWARE
    mixed, views = combine(project, more='Flight 2\nModel')
    assert project[mixed].source == SIM
    assert 'Model is not listed as a source of Cruise' in words(views)
    profile, _ = make(project, SHAPE, max_breakpoints=12, limit=mixed, derivation='Record')
    margined, _ = make(project, MARGIN, specification=profile, preset='nasa_qualification',
                       derivation='Record')
    assert project[profile].source == project[margined].source == SIM
    project['Flight 1'].source = None
    unknown, _ = combine(project)
    assert project[unknown].source is None


def test_looking_changes_nothing(project, validate):
    before, journal = list(project), len(project.journal)
    views = run(project, COMBINE, source='Flight 1', more='Flight 2', derivation='Record')
    wire_views(views, validate)
    assert [s['role'] for s in views[0]['series']].count('measured') == 6
    assert views[0]['series'][-1]['role'] == 'limit'
    assert list(project) == before and len(project.journal) == journal
    assert project['Record'].steps == []


def test_a_set_that_is_not_one_quantity_or_dof_is_refused(project):
    project.add('Shock', Srs(LINES, [np.ones(LINES.size)], response_dof=['1Z+'], q=10.0,
                             ordinate_dim='acceleration'))
    with pytest.raises(ProtocolError):
        combine(project, more='Shock')
    other = spectra(1.0)
    other.response_dof = ['2Z+'] * 3
    project.add('Elsewhere', other)
    with pytest.raises(ProtocolError, match='records of one channel'):
        combine(project, more='Elsewhere', dof='5Z+')
    with pytest.raises(ProtocolError, match='name the DOF'):
        combine(project, more='Elsewhere', pool_channels=True)
    added, _ = combine(project, more='Elsewhere', dof='5Z+', pool_channels=True)
    assert list(project[added].response_dof) == ['5Z+']


def test_derive_combines_sources_the_same_way(project):
    """One path: a derived specification rests on the limit Combine Sources gives."""
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='model', weight=0.5, uncertainty_db=3.0)
    limit, _ = combine(project, more='Flight 2\nModel')
    combined = last(project)
    added, _ = make(project, DERIVE, source='Flight 1', more='Flight 2\nModel',
                    max_breakpoints=12, derivation='Record')
    step = last(project)
    assert step['quality'][:3] == combined['quality'][:3] and step['presets'] == combined['presets']
    assert (step['params']['weights'], step['params']['adders']) == (
        combined['params']['weights'], combined['params']['adders'])
    fit = fl.fit_envelope(direct(project, 'tolerance', ('Flight 1', 'Flight 2', 'Model'),
                                 weight={'Model': 0.5}, adder_db={'Model': 3.0}))
    np.testing.assert_allclose(project[added].ordinate[0].real, fit.levels, rtol=1e-9)
    assert project[limit].source == project[added].source == SIM
    assert replayed(project)
    # and a renamed source is followed when it is worked out again
    project.rename('Model', 'Prediction')
    before = project[added].ordinate.copy()
    project.refresh(added)
    np.testing.assert_allclose(project[added].ordinate, before)


@pytest.mark.parametrize('op_id', [COMBINE, DERIVE, 'project.field_limit'])
def test_one_record_nobody_chose_a_statistic_for_gives_its_own_levels(project, op_id):
    """The statistic a form opens at needs a scatter, which one record has none of; one a person
    chose is refused in words, and a scatter stated makes a limit of it."""
    given = {'source': 'Flight 1', 'records': '1', 'max_breakpoints': 12, 'derivation': 'Record'}
    if op_id == COMBINE:
        del given['max_breakpoints']
    op = OPS[op_id]
    chosen = {each.name: each.default for each in op.params}['statistic']
    values = op.resolve({**given, 'keep': True, 'statistic': chosen}, objects={
        n: projects.kind_of(obj) for n, obj in project.items()})
    with pytest.raises(ProtocolError, match='one record has no scatter'):
        op.run(project, values)

    before = dict(project)
    views = acting.with_preselected(['statistic'], op.run, project, values)
    assert 'One record has no scatter, so the limit is its own levels' in words(views)
    if op_id != 'project.field_limit':
        assert 'One record has no scatter' in last(project)['note'] and replayed(project)
    if op_id == COMBINE:
        (limit,) = made_since(project, before)
        np.testing.assert_allclose(project[limit].ordinate[0].real,
                                   project['Flight 1'].ordinate[0].real, rtol=1e-9)
    assert 'its own levels' not in words(run(project, op_id, **{**given, 'sigma_db': 3.0}))


# ---- Shape ----------------------------------------------------------------------------------


@pytest.mark.parametrize('shape', ['plateau', 'lines'])
def test_a_profile_is_the_mathematics_own_and_never_under_its_limit(project, validate, shape):
    added, views = shaped(project, shape=shape)
    wire_views(views, validate)
    limit = fl.field_limit(fl.gather(project[last(project)['reads'][0]['name']]), 'envelope')
    fit = (ps.plateau(limit, 3.0) if shape == 'plateau'
           else ps.breakpoint_trade(limit, 3.0, 12).chosen)
    spec = project[added]
    np.testing.assert_allclose(spec.abscissa, fit.frequencies)
    np.testing.assert_allclose(spec.ordinate[0].real, fit.levels, rtol=1e-9)
    strip = ps.overshoot((spec.abscissa, spec.ordinate[0].real), 1.5, limit)
    assert strip.lowest > -1e-5 and strip.highest <= 3.0 + 1e-6
    # the strip the screen draws is that reading
    np.testing.assert_allclose(views[1]['series'][0]['y'], strip.db, atol=1e-9)
    assert len(views[2]['rows']) == len(strip.bands)
    step = last(project)
    assert (step['stage'], step['operation']) == ('shape', SHAPE)
    assert step['presets'][0]['name'].endswith("this project's own")
    assert kinds(step) == [] and replayed(project)


def test_a_plateau_keeps_to_the_slopes_given(project):
    added, _ = shaped(project, slopes='0, 6, -6', max_overshoot_db=6.0)
    spec = project[added]
    slopes = 10 * np.diff(np.log10(spec.ordinate[0].real)) / np.diff(np.log2(spec.abscissa))
    assert all(min(abs(s - a) for a in (-6, 0, 6)) < 1e-6 for s in slopes)
    with pytest.raises(ProtocolError, match='zero must be'):
        shaped(project, slopes='3, 6')


@pytest.mark.parametrize('shape', ['plateau', 'lines'])
def test_the_breakpoints_allowed_are_held_and_what_they_cost_is_a_finding(project, shape):
    added, views = shaped(project, shape=shape, max_breakpoints=2, max_overshoot_db=1.0)
    assert len(project[added].abscissa) == 2
    assert kinds(last(project)) == ['profile_overshoot']
    assert 'against 1' in words(views)


def test_the_profile_preview_draws_the_sources_and_makes_nothing(project, validate):
    limit, _ = combine(project)
    before = list(project)
    views = run(project, SHAPE, max_breakpoints=12, limit=limit, derivation='Record')
    wire_views(views, validate)
    assert [s['role'] for s in views[0]['series']] == ['measured'] * 6 + ['limit', 'reference']
    assert list(project) == before and len(project['Record'].steps) == 1


def test_only_a_limit_is_shaped(project):
    with pytest.raises(ProtocolError, match='Combine Sources'):
        run(project, SHAPE, max_breakpoints=12, limit='Flight 1')


@pytest.mark.parametrize(('f', 'y'), [
    ([20.0], [1.0]), ([20.0, 20.0], [1.0, 1.0]), ([0.0, 20.0], [1.0, 1.0]),
    ([20.0, 50.0], [1.0, 0.0]), ([50.0, 20.0], [1.0, 1.0]), ([20.0, 50.0], [1.0, np.nan])])
def test_what_a_controller_refuses_is_refused(f, y):
    with pytest.raises(ProtocolError, match='controller'):
        rnd.controller_accepts(f, y)
    rnd.controller_accepts([20.0, 50.0], [1.0, 2.0])


def test_the_breakpoints_suggested_are_the_fewest_and_say_why(project):
    limit, _ = combine(project)
    before = list(project)
    for shape in ('plateau', 'lines'):
        said = rnd.suggest_breakpoints(project, {'limit': limit, 'shape': shape})
        assert 'the fewest' in said['reason'] and list(project) == before
        make(project, SHAPE, limit=limit, shape=shape, derivation='Record',
             max_breakpoints=said['value'])
        assert kinds(last(project)) == []
        make(project, SHAPE, limit=limit, shape=shape, derivation='Record',
             max_breakpoints=max(said['value'] - 1, 2))
        assert kinds(last(project)) == ['profile_overshoot']
        before = list(project)
    with pytest.raises(ProtocolError, match='pick a limit'):
        rnd.suggest_breakpoints(project, {'limit': ''})


def served(project, monkeypatch, *asked):
    """What a connection to the service answers each of these requests with `project` open."""
    import asyncio

    from hertzforge.service.server import Connection, Service

    connection = Connection(Service(workers=1), None)
    connection.project = projects.OpenProject(project)

    async def still(_op):
        return None

    monkeypatch.setattr(connection, 'heartbeat', still)

    async def each():
        return [await (connection.project_op(params) if method == 'op.run'
                       else connection.project_request(method, params))
                for method, params in asked]
    try:
        return asyncio.run(each())
    finally:
        connection.service.close()


def test_the_three_steps_run_through_the_service(project, monkeypatch):
    limit, profile = 'Cruise Limit', 'Cruise Limit Profile'
    combining = {'source': 'Flight 1', 'more': 'Flight 2', 'derivation': 'Record'}
    shaping = {'limit': limit, 'derivation': 'Record', 'max_breakpoints': 12}
    margin = {'specification': profile, 'preset': 'smc_qualification', 'derivation': 'Record'}
    out = served(
        project, monkeypatch,
        ('op.run', {'op': COMBINE, 'params': {**combining, 'keep': False}, 'preview': True}),
        ('op.run', {'op': COMBINE, 'params': {**combining, 'keep': True}}),
        ('project.suggest_breakpoints', {**shaping, 'max_overshoot_db': 3.0}),
        ('op.run', {'op': SHAPE, 'params': {**shaping, 'keep': False}, 'preview': True}),
        ('op.run', {'op': SHAPE, 'params': {**shaping, 'keep': True}}),
        ('op.run', {'op': MARGIN, 'params': margin, 'preview': True}),
        ('op.run', {'op': MARGIN, 'params': margin}))
    assert [s['role'] for s in out[0]['views'][0]['series']].count('measured') == 6
    assert set(out[2]) == {'value', 'reason'}
    assert [s['operation'] for s in project['Record'].steps] == [COMBINE, SHAPE, MARGIN]
    want = ps.plateau(direct(project, 'tolerance'), 3.0)
    assert out[2]['value'] == want.breakpoints
    np.testing.assert_allclose(project[f'{profile} with Margin'].ordinate[0].real,
                               want.levels * 10 ** 0.6, rtol=1e-9)
    assert replayed(project)


# ---- a workmanship floor ----------------------------------------------------------------------

FLOOR = 'project.workmanship_floor'
G2 = 9.80665 ** 2


def low_profile(project, name='Low', levels=(0.001, 0.2, 0.2, 0.002),
                dim='acceleration**2/frequency'):
    """A specification in g^2/Hz of these levels at 20, 100, 200 and 2000 Hz, kept."""
    return project.add(name, Specification(
        np.array([20.0, 100.0, 200.0, 2000.0]), np.array([levels], dtype=complex) * G2,
        response_dof=['1Z+'], reference_dof=['1Z+'], ordinate_dim=dim))


@pytest.mark.parametrize('floor', sorted(ps.FLOORS))
def test_a_floor_raises_what_is_under_it_and_says_whose_the_level_is(project, validate, floor):
    low = low_profile(project)
    before = project[low].ordinate.copy()
    made, views = make(project, FLOOR, specification=low, floor=floor, derivation='Record')
    wire_views(views, validate)
    chosen = ps.FLOORS[floor]
    at = np.geomspace(20.0, 2000.0, 501)
    own = log_interpolate(at, project[low].abscissa, before[0].real)
    want = np.maximum(own, G2 * log_interpolate(at, chosen.frequencies, chosen.levels_g))
    got = log_interpolate(at, project[made].abscissa, project[made].ordinate[0].real)
    np.testing.assert_allclose(got, want, rtol=1e-9)
    np.testing.assert_array_equal(project[low].ordinate, before)
    step = last(project)
    (found,) = findings_of(step, 'level_from_floor')
    assert (step['stage'], found['severity']) == ('shape', 'note')
    assert found['record_name'] == made and "the floor's, not the data's" in found['effect']
    assert found['measured'] == pytest.approx(10 * np.log10((want / own).max()), abs=1e-6)
    (preset,) = step['presets']
    assert preset['reference'] == chosen.reference and preset['sets']['floor'] == floor
    # what is the floor's of the whole mean square
    fine = np.geomspace(20.0, 2000.0, 200001)
    own = log_interpolate(fine, project[low].abscissa, before[0].real)
    level = log_interpolate(fine, project[made].abscissa, project[made].ordinate[0].real)
    share = np.trapezoid(np.where(level > own * (1 + 1e-9), level, 0.0), fine)
    assert found['details']['share'] == pytest.approx(share / np.trapezoid(level, fine), rel=1e-3)
    assert 'mean square the floor added' in words(views) and replayed(project)


def test_no_floor_is_picked_for_the_user_and_a_preview_makes_nothing(project, monkeypatch):
    low = low_profile(project)
    with pytest.raises(ProtocolError, match='needs Floor'):
        make(project, FLOOR, specification=low, derivation='Record')
    before = list(project)
    (out,) = served(project, monkeypatch, ('op.run', {'op': FLOOR, 'preview': True, 'params': {
        'specification': low, 'floor': 'nasa_heavy', 'derivation': 'Record'}}))
    assert 'Bands raised to the floor' in str(out)
    assert list(project) == before and len(project['Record'].steps) == 0


def test_an_own_floor_is_in_the_unit_chosen_and_gives_its_reason(project):
    low = low_profile(project)
    own = {'specification': low, 'floor': 'free', 'levels': '20: 0.01\n2000: 0.01',
           'derivation': 'Record'}
    with pytest.raises(ProtocolError, match='needs its reason'):
        make(project, FLOOR, **own)
    with pytest.raises(ProtocolError, match='choose the unit'):
        make(project, FLOOR, **own, reason='House rule')
    in_g, _ = make(project, FLOOR, **own, reason='House rule', unit='g2')
    assert project[in_g].ordinate[0].real.min() == pytest.approx(0.01 * G2)
    assert last(project)['presets'][0]['sets']['unit'] == 'g²/Hz'
    assert 'House rule' in last(project)['note']
    in_si, _ = make(project, FLOOR, **{**own, 'levels': '20: 0.5\n2000: 0.5'}, unit='si',
                    reason='House rule')
    assert project[in_si].ordinate[0].real.min() == pytest.approx(0.5)
    for wrong in ('20: 0.01', '80: 1\n20: 1', '20: 0\n80: 1', '0: 1\n20: 1'):
        with pytest.raises(ProtocolError, match='at least two breakpoints'):
            make(project, FLOOR, **{**own, 'levels': wrong}, reason='House rule', unit='g2')
    with pytest.raises(ProtocolError, match='pick Own floor'):
        make(project, FLOOR, **{**own, 'floor': 'nasa_heavy'})


def test_a_profile_over_the_floor_is_not_changed_and_the_step_says_so(project):
    high = low_profile(project, 'High', (1.0, 1.0, 1.0, 1.0))
    before = list(project)
    views = run(project, FLOOR, specification=high, floor='nasa_component', derivation='Record')
    assert list(project) == before and kinds(last(project)) == []
    assert 'nothing was changed' in last(project)['note'] and 'nothing was changed' in words(views)
    assert replayed(project)


def test_a_floor_past_the_profile_and_one_after_a_margin_are_said(project):
    narrow = project.add('Narrow', written(np.array([50.0, 1000.0]), np.array([1e-3, 1e-3]) * G2))
    make(project, FLOOR, specification=narrow, floor='nasa_heavy', derivation='Record')
    (found,) = findings_of(last(project), 'floor_beyond_profile')
    assert found['severity'] == 'look' and found['bands'] == [[20.0, 50.0], [1000.0, 2000.0]]
    more, _ = make(project, MARGIN, specification=low_profile(project), derivation='Record',
                   preset='nasa_qualification')
    make(project, FLOOR, specification=more, floor='nasa_heavy', derivation='Record')
    assert '+3 dB of margin' in last(project)['note']


def test_a_floor_is_refused_where_it_would_mean_nothing(project):
    given = {'floor': 'nasa_heavy', 'derivation': 'Record'}
    force = low_profile(project, 'Force', dim='force**2/frequency')
    with pytest.raises(ProtocolError, match='acceleration density'):
        make(project, FLOOR, specification=force, **given)
    lines = low_profile(project, 'Lines')
    project[lines].interpolation = 'bin'
    with pytest.raises(ProtocolError, match="controller's lines"):
        make(project, FLOOR, specification=lines, **given)
    f = np.array([20.0, 2000.0])
    crossed = Specification(f, np.full((4, 2), 1e-4 + 0j), response_dof=['1Z+', '1Z+', '2Z+', '2Z+'],
                            reference_dof=['1Z+', '2Z+', '1Z+', '2Z+'],
                            ordinate_dim='acceleration**2/frequency')
    project.add('Crossed', crossed)
    with pytest.raises(ProtocolError, match='cross terms'):
        make(project, FLOOR, specification='Crossed', **given)


def test_an_edit_after_a_floor_is_still_held_to_the_limit(project):
    profile, _ = shaped(project)
    top = float(project[profile].ordinate.real.max())
    raised, _ = make(project, FLOOR, specification=profile, floor='free', unit='si',
                     levels=f'20: {top / 2:g}\n2000: {top / 2:g}', reason='House rule',
                     derivation='Record')
    row = int(np.argmax(project[raised].ordinate[0].real)) + 1
    run(project, 'project.set_breakpoint', row=row, column='1Z+', value=f'{top / 100:g}',
        specification=raised, derivation='Record')
    assert 'profile_under_limit' in kinds(last(project))


# ---- Margin ---------------------------------------------------------------------------------


@pytest.mark.parametrize('name', list(MARGINS))
def test_a_margin_is_its_own_step_with_its_source(project, validate, name):
    profile, _ = shaped(project)
    added, views = make(project, MARGIN, specification=profile, preset=name, derivation='Record')
    wire_views(views, validate)
    step, chosen = last(project), MARGINS[name]
    np.testing.assert_allclose(project[added].ordinate.real,
                               project[profile].ordinate.real * 10 ** (chosen.decibels / 10))
    assert (step['stage'], step['operation']) == ('margin_duration', MARGIN)
    assert step['presets'] == [{'name': name, 'reference': chosen.reference,
                                'sets': {'margin_db': chosen.decibels}}]
    assert step['params']['margin_db'] == chosen.decibels
    assert replayed(project)


def test_an_own_margin_gives_its_reason_and_a_preset_is_not_contradicted(project):
    profile, _ = shaped(project)
    with pytest.raises(ProtocolError, match='needs its reason'):
        make(project, MARGIN, specification=profile, margin_db=2.0)
    with pytest.raises(ProtocolError, match='is not the 6 dB'):
        make(project, MARGIN, specification=profile, preset='smc_qualification', margin_db=2.0)
    make(project, MARGIN, specification=profile, margin_db=2.0, reason='Unit spread',
         derivation='Record')
    assert 'Unit spread' in last(project)['note'] and last(project)['presets'][0]['reference'] == ''


def test_two_presets_are_never_added_and_a_second_margin_is_said(project):
    profile, _ = shaped(project)
    first, _ = make(project, MARGIN, specification=profile, preset='nasa_qualification',
                    derivation='Record')
    with pytest.raises(ProtocolError, match='already carries NASA-STD-7001 qualification'):
        make(project, MARGIN, specification=first, preset='smc_qualification', derivation='Record')
    _, views = make(project, MARGIN, specification=first, margin_db=1.0, reason='Own',
                    derivation='Record')
    assert '+4 dB in all' in words(views)


def named_in(error):
    return str(error.value).split('"')[1]


def lowering(project, profile):
    """Each way a derivation can take a margin under zero."""
    return {
        MARGIN: {'specification': profile, 'margin_db': -3.0, 'reason': 'Agreed'},
        'project.scale_specification': {'specification': profile, 'decibels': -3.0},
        DERIVE: {'source': 'Flight 1', 'margin_db': -3.0, 'max_breakpoints': 12}}


@pytest.mark.parametrize('op_id', [MARGIN, 'project.scale_specification', DERIVE])
def test_a_margin_under_zero_needs_a_persons_acceptance_in_the_record(project, op_id):
    profile, _ = shaped(project)
    given = {**lowering(project, profile)[op_id], 'derivation': 'Record'}
    held, count = content_hash(project[profile]), len(project['Record'].steps)
    with pytest.raises(ProtocolError, match='Accept a Finding') as error:
        make(project, op_id, **given)
    assert content_hash(project[profile]) == held and len(project['Record'].steps) == count
    accept = {'derivation': 'Record', 'finding': named_in(error), 'by': 'A. Person'}
    with pytest.raises(ProtocolError, match="person's alone"):
        run(project, 'project.accept_derivation_finding', 'helper', **accept)
    with pytest.raises(ProtocolError, match='Accept a Finding'):
        make(project, op_id, 'helper', **given)
    run(project, 'project.accept_derivation_finding', **accept)
    # of three decibels, and of no other margin
    more = {**given, **{k: -4.0 for k in ('margin_db', 'decibels') if k in given}}
    with pytest.raises(ProtocolError, match='-4 dB'):
        make(project, op_id, **more)
    make(project, op_id, **given)
    # held where an issue looks for it, under the name that was accepted
    (found,) = [f for e in last(project)['quality'] for f in e.get('findings', ())
                if f['kind'] == 'margin_below_zero']
    held = SpecifyFinding.from_dict(found)
    assert unmarked(held.describe()) == f'{unmarked(held.in_words(accept["finding"]))}. {found["effect"]}'
    assert found['person_only']
    assert being_replayed() is None
    if op_id != 'project.scale_specification':       # an edit in place is not run again
        assert replayed(project)


def test_a_margin_under_zero_is_not_taken_outside_a_derivation(project):
    profile, _ = shaped(project)
    with pytest.raises(ProtocolError, match='only as a step of a derivation'):
        make(project, MARGIN, specification=profile, margin_db=-1.0, reason='Agreed')


def test_an_acceptance_is_of_the_levels_it_was_given_for(project):
    profile, _ = shaped(project)
    given = {'specification': profile, 'margin_db': -3.0, 'reason': 'Agreed',
             'derivation': 'Record'}
    with pytest.raises(ProtocolError) as error:
        make(project, MARGIN, **given)
    run(project, 'project.accept_derivation_finding', derivation='Record',
        finding=named_in(error), by='A. Person')
    run(project, 'project.scale_specification', specification=profile, decibels=1.0)
    with pytest.raises(ProtocolError, match='Accept a Finding'):
        make(project, MARGIN, **given)


# ---- the edits in place, and the readings ---------------------------------------------------

EDITS = {
    'project.edit_specification': ({'warning': '-2, 2'}, 'shape'),
    'project.set_breakpoint': ({'row': 1, 'column': '1Z+', 'value': '0.5'}, 'shape'),
    'project.add_breakpoint': ({'frequency': 100.0}, 'shape'),
    'project.remove_breakpoint': ({'frequency': None}, 'shape'),
    'project.set_band_edge': ({'decibels': 4.0}, 'shape'),
    'project.scale_specification': ({'decibels': 2.0}, 'margin_duration')}


@pytest.mark.parametrize('op_id', list(EDITS))
def test_an_edit_records_itself_only_when_told_to(project, op_id):
    profile, _ = shaped(project)
    given, stage = EDITS[op_id]
    if 'frequency' in given and given['frequency'] is None:
        given = {'frequency': float(project[profile].abscissa[1])}
    (copy,) = project.duplicate(profile)
    steps, journal = len(project['Record'].steps), len(project.journal)
    plain = run(project, op_id, specification=copy, **given)
    assert len(project['Record'].steps) == steps, 'nothing is recorded that was not asked for'
    assert len(project.journal) == journal + 1
    told = run(project, op_id, specification=profile, derivation='Record', **given)
    # the same edit and the same views, by the name of what was edited
    assert content_hash(project[copy]) == content_hash(project[profile]) or \
        np.array_equal(project[copy].ordinate, project[profile].ordinate)
    assert str(plain).replace(copy, profile) == str(told)
    step = last(project)
    assert (len(project['Record'].steps), step['stage'], step['operation']) == (
        steps + 1, stage, op_id)
    assert [e['name'] for e in step['reads']] == [e['name'] for e in step['produced']] == [profile]
    assert step['note'].startswith(f'{profile}: ') and 'derivation' not in step['params']


def test_an_edit_says_what_it_did_to_the_levels(project):
    profile, _ = shaped(project)
    run(project, 'project.scale_specification', specification=profile, decibels=2.0,
        derivation='Record')
    assert last(project)['note'] == f'{profile}: raised by up to 2.00 dB.'
    run(project, 'project.set_band_edge', specification=profile, decibels=4.0,
        derivation='Record')
    assert last(project)['note'] == f'{profile}: its levels were not changed.'


def findings_of(step, kind=None):
    return [f for entry in step.get('quality', ()) for f in entry.get('findings', ())
            if kind in (None, f['kind'])]


def test_a_profile_edited_below_its_limit_waits_for_a_person(project):
    profile, _ = shaped(project)
    edit = {'specification': profile, 'derivation': 'Record'}
    run(project, 'project.scale_specification', decibels=2.0, **edit)
    assert kinds(last(project)) == []
    top = float(np.max(project[profile].ordinate.real))
    row = int(np.argmax(project[profile].ordinate[0].real)) + 1
    run(project, 'project.set_breakpoint', row=row, column='1Z+',
        value=f'{top / 100.0:g}', **edit)
    (found,) = [f for e in last(project)['quality'] for f in e.get('findings', ())]
    assert (found['kind'], found['severity']) == ('profile_under_limit', 'blocks')
    assert 10.0 < found['measured'] < 20.0 and found['unit'] == 'dB'
    said = run(project, 'project.open_findings', derivation='Record')
    assert 'Profile below its limit' in words(said)
    with pytest.raises(ProtocolError, match='Profile below its limit'):
        run(project, 'project.issue_derivation', with_open=True, derivation='Record', specification=profile,
            by='A. Person')
    run(project, 'project.accept_derivation_finding', derivation='Record', by='A. Person',
        finding=SpecifyFinding.from_dict(found).name, text='A tone nobody will play')
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation='Record', specification=profile,
        by='A. Person')


def test_a_segment_steeper_than_wanted_is_a_finding_to_look_at(project, validate):
    p = project
    x = np.array([20.0, 100.0, 110.0, 140.0, 2000.0])
    y = np.array([1.0, 1.0, 100.0, 1.0, 1.0])
    f = np.geomspace(20.0, 2000.0, 200)
    peak = Psd(f, log_interpolate(f, x, y)[None, :], response_dof=['1Z+'],
               ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    p.add('Peak', peak)
    given = {'limit': 'Peak', 'shape': 'lines', 'max_overshoot_db': 1.0, 'derivation': 'Record',
             'max_breakpoints': 12}
    profile, views = make(p, SHAPE, **given)
    wire_views(views, validate)
    (found,) = findings_of(last(p), 'profile_slope')
    slopes = np.diff(10 * np.log10(p[profile].ordinate[0].real)) / np.diff(
        np.log2(p[profile].abscissa))
    assert (found['severity'], found['limit']) == ('look', ps.STEEPEST_DB)
    assert found['measured'] == pytest.approx(np.abs(slopes).max())
    assert len(found['bands']) == int(np.sum(np.abs(slopes) > ps.STEEPEST_DB))
    assert found['record_name'] == profile and 'Slope steeper than wanted' in words(views)
    assert any(each['name'] == "Steepest slope, this project's own"
               and each['sets'] == {'max_slope': 12.0} for each in last(p)['presets'])
    # a tolerance leaves the slope as it was: it is said once, at the step that drew it
    shaped = len(p['Record'].steps)
    run(p, 'project.set_tolerance', specification=profile, alarm_db=3.0, abort_db=6.0,
        derivation='Record')
    life = p[p['Record'].environment]
    (open_,) = [each for each in open_findings(p, p['Record'], life, life.event('Cruise'))
                if each.kind == 'profile_slope']
    assert open_.step == shaped - 1 and f'o step {shaped} again' in open_.action
    # it blocks nothing: what is left to accept is only that no event lists the peak
    with pytest.raises(ProtocolError) as refusal:
        run(p, 'project.issue_derivation', with_open=True, derivation='Record', specification=profile,
            by='A. Person')
    assert 'Not a source of the event' in str(refusal.value)
    assert 'Slope' not in str(refusal.value)
    # a steeper slope may be stated, which an edit then keeps to
    run(p, 'project.start_derivation', event='Cruise', name='Second')
    gentle, _ = make(p, SHAPE, **{**given, 'derivation': 'Second'}, max_slope=500.0)
    assert 'profile_slope' not in kinds(p['Second'].steps[-1])
    run(p, 'project.set_band_edge', specification=gentle, decibels=4.0, derivation='Second')
    assert 'profile_slope' not in kinds(p['Second'].steps[-1])


def test_an_edit_that_makes_a_segment_steep_says_so(project):
    profile, _ = shaped(project)
    assert 'profile_slope' not in kinds(last(project))
    f, y = project[profile].abscissa, project[profile].ordinate[0].real
    run(project, 'project.set_breakpoint', row=1, column='1Z+', value=f'{1e4 * y[0]:g}',
        specification=profile, derivation='Record')
    (found,) = findings_of(last(project), 'profile_slope')
    assert found['bands'] == [[f[0], f[1]]] and found['details']['slopes_db_per_octave'][0] < -12.0


def test_a_profile_cut_short_is_not_said_to_be_below_its_limit(project):
    """Ends moved in along the profile's own lines leave every level as it was, to rounding."""
    profile, _ = shaped(project, shape='lines')
    edit = {'specification': profile, 'derivation': 'Record'}
    f = project[profile].abscissa
    for edge in (1.1 * f[0], 0.9 * f[-1]):
        run(project, 'project.add_breakpoint', frequency=float(edge), **edit)
    for edge in (f[0], f[-1]):
        run(project, 'project.remove_breakpoint', frequency=float(edge), **edit)
    assert kinds(last(project)) == ['profile_ends_short']
    (found,) = [f for e in last(project)['quality'] for f in e.get('findings', ())]
    assert found['measured'] > 0 and found['unit'] == 'lines' and found['severity'] == 'look'
    assert 'Profile below its limit' not in words(run(project, 'project.open_findings'))


@pytest.mark.parametrize('under', [1e-15, 1e-9, 5e-6])
def test_a_difference_the_size_of_rounding_is_never_a_finding(project, under):
    profile, _ = shaped(project)
    limit = project[last(project)['reads'][0]['name']]
    spec = project[profile]
    # the profile laid on its limit, less a hair
    project[profile] = written(limit.abscissa, limit.ordinate[0].real * 10.0 ** (-under / 10.0))
    assert rnd.under_limit(project, 'Record', profile) == []
    project[profile] = written(limit.abscissa, limit.ordinate[0].real * 10.0 ** (-0.01 / 10.0))
    assert [each.kind for each in rnd.under_limit(project, 'Record', profile)] == [
        'profile_under_limit']
    assert spec is not project[profile]


@pytest.mark.parametrize('shape', ['plateau', 'lines'])
def test_a_person_states_the_band_a_specification_covers(project, validate, shape):
    limit, _ = combine(project)
    f = project[limit].abscissa
    low, high = float(np.sqrt(f[2] * f[3])), float(np.sqrt(f[-3] * f[-2]))
    added, views = make(project, SHAPE, max_breakpoints=12, limit=limit, shape=shape, low=low, high=high,
                        derivation='Record')
    wire_views(views, validate)
    spec, step = project[added], last(project)
    assert (spec.abscissa[0], spec.abscissa[-1]) == pytest.approx((low, high), rel=1e-12)
    assert (step['params']['low'], step['params']['high']) == (low, high)
    assert step['chosen']['low'] == {'by': 'person'}
    # what was cut is said: three lines below and two above
    said = f'The limit was cut to {digits(low)} to {digits(high)} Hz'
    assert said in step['note'] and '3 of its lines below and 2 above' in step['note']
    # and it is over the limit between two of its lines, at the ends as well
    line = 10.0 * np.log10(log_interpolate(np.array([low, high]), f,
                                           project[limit].ordinate[0].real))
    ends = 10.0 * np.log10(spec.ordinate[0].real[[0, -1]])
    assert np.all(ends >= line - 1e-5)
    # the band was stated, so an edit after it leaves nothing open for the lines outside
    run(project, MARGIN, specification=added, preset='nasa_protoflight', derivation='Record')
    assert kinds(last(project)) == []
    assert replayed(project)


@pytest.mark.parametrize(('given', 'said'), [
    ({'low': 1e-3}, 'nothing is carried past'), ({'high': 1e6}, 'nothing is carried past'),
    ({'low': 500.0, 'high': 400.0}, 'ends above where it starts')])
def test_a_band_the_limit_does_not_hold_is_refused(project, given, said):
    limit, _ = combine(project)
    with pytest.raises(ProtocolError, match=said):
        make(project, SHAPE, limit=limit, derivation='Record', max_breakpoints=12, **given)


def test_a_profile_is_recomputed_as_it_was_and_the_rest_by_their_steps(project):
    limit, _ = combine(project)
    profile, _ = make(project, SHAPE, max_breakpoints=12, limit=limit, derivation='Record')
    before = content_hash(project[profile])
    project.refresh(profile)
    assert content_hash(project[profile]) == before
    with pytest.raises(ValueError, match="what step 1 of 'Record' made"):
        project.refresh(limit)


def test_a_sheet_opened_and_left_records_nothing(project):
    profile, _ = shaped(project)
    steps = len(project['Record'].steps)
    run(project, 'project.edit_specification', specification=profile, derivation='Record')
    assert len(project['Record'].steps) == steps


@pytest.mark.parametrize(('op_id', 'stage'), [('project.fatigue', 'margin_duration')])
def test_a_reading_records_itself_only_when_told_to(project, op_id, stage):
    given = {'source': 'Flight 1', **({'duration': 60.0} if op_id.endswith('fatigue') else {})}
    before = list(project)
    plain = run(project, op_id, **given)
    assert project['Record'].steps == []
    told = run(project, op_id, derivation='Record', **given)
    assert str(plain) == str(told) and list(project) == before
    step = last(project)
    assert (step['stage'], step['operation'], step['produced']) == (stage, op_id, [])
    assert [e['name'] for e in step['reads']] == ['Flight 1'] and step['note']


def test_a_limit_is_read_with_the_events_uncertainty(project):
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='model', uncertainty_db=3.0)
    views = run(project, 'project.field_limit', source='Model', derivation='Record')
    assert '3 dB of uncertainty added to Model, as the event states' in words(views)
    (entry,) = last(project)['quality']
    assert entry['applied'] == {'weight': 1.0, 'uncertainty_db': 3.0}
    (rms, plain) = (next(row['value'] for row in each[-1]['rows'] if row['label'] == 'Limit rms')
                    for each in (views, run(project, 'project.field_limit', source='Model')))
    assert 20.0 * np.log10(rms / plain) == pytest.approx(3.0)


# ---- what is refused, and who may ask -------------------------------------------------------


def test_a_changed_source_fails_the_replay(project):
    profile, _ = shaped(project)
    make(project, MARGIN, specification=profile, preset='smc_qualification', derivation='Record')
    assert replayed(project)
    project['Flight 2'].ordinate[:] *= 2.0
    assert not replayed(project)


def test_an_issued_specification_and_its_record_take_no_more(project):
    profile, _ = shaped(project)
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, derivation='Record', specification=profile,
        by='A. Person')
    held = content_hash(project[profile])
    for op_id, (given, _stage) in EDITS.items():
        given = {**given, **({'frequency': 100.0} if 'frequency' in given else {})}
        if op_id == 'project.remove_breakpoint':
            given = {'frequency': float(project[profile].abscissa[1])}
        with pytest.raises(ProtocolError, match='issued'):
            run(project, op_id, specification=profile, **given)
        with pytest.raises(ProtocolError, match='issued'):
            run(project, op_id, specification=profile, derivation='Record', **given)
    before = list(project)
    for call in (lambda: combine(project),
                 lambda: make(project, SHAPE, max_breakpoints=12, limit='Cruise Limit', derivation='Record'),
                 lambda: make(project, MARGIN, specification=profile, preset='smc_qualification',
                              derivation='Record')):
        with pytest.raises(ProtocolError, match='was issued as revision'):
            call()
    assert content_hash(project[profile]) == held and list(project) == before


def test_an_agent_needs_the_level_to_plan():
    for op_id in (COMBINE, SHAPE, MARGIN):
        assert agent_levels.OPERATIONS[op_id] == agent_levels.PLAN
        with pytest.raises(ProtocolError, match='needs level'):
            agent_levels.admit(agent_levels.PLAN - 1, 'helper', 'op.run', {'op': op_id})
        agent_levels.admit(agent_levels.PLAN, 'helper', 'op.run', {'op': op_id})
    agent_levels.admit(agent_levels.OBSERVE, 'helper', 'project.suggest_breakpoints', {})


def test_the_stages_offer_them_to_an_event_with_a_density():
    from hertzforge.service.ops_environment import offered_at

    for stage, op_id in (('combine', COMBINE), ('shape', SHAPE), ('margin_duration', MARGIN)):
        for kind in ('random', 'random_and_tones'):
            assert op_id in offered_at(stage, kind)
        assert op_id not in offered_at(stage, 'shock')


# ---- the order of a margin and a floor --------------------------------------------------------


def with_margin_of(project, preset='free', db=3.0, name='Low'):
    own = {'margin_db': db, 'reason': 'House rule'} if preset == 'free' else {}
    added, _ = make(project, MARGIN, specification=low_profile(project, name), preset=preset,
                    derivation='Record', **own)
    return added


def at_20(project, name):
    return project[name].ordinate[0].real[0] / G2


OWN_FLAT = {'floor': 'free', 'levels': '20: 0.01\n2000: 0.01', 'unit': 'g2',
            'reason': 'House rule'}


@pytest.mark.parametrize(('preset', 'floor', 'order', 'level'), [
    ('nasa_protoflight', {'floor': 'nasa_heavy'}, 'margin_first', 0.01),
    ('nasa_qualification', {'floor': 'nasa_heavy'}, 'floor_first', 0.01 * 10 ** 0.3),
    ('nasa_qualification', OWN_FLAT, 'floor_first', 0.01 * 10 ** 0.3),
    ('nasa_protoflight', OWN_FLAT, 'margin_first', 0.01)])
def test_a_margin_and_a_floor_go_in_the_order_of_the_margins_document(
        project, preset, floor, order, level):
    from hertzforge.core.mission import MARGIN_ORDERS, ORDER_WORDS

    added = with_margin_of(project, preset)
    made, views = make(project, FLOOR, specification=added, derivation='Record', **floor)
    assert at_20(project, made) == pytest.approx(level, rel=1e-9)
    step = last(project)
    assert step['params']['order'] == order and step['chosen']['order']['by'] == 'default'
    assert {'name': f'Order of margin and floor, {preset}', 'sets': {'order': order},
            'reference': MARGIN_ORDERS[preset].reference} in step['presets']
    assert ORDER_WORDS[order] in step['note'] and ORDER_WORDS[order] in words(views)
    # where the profile is over the floor it carries its margin and no more
    top = project[made].ordinate[0].real.max()
    assert top == pytest.approx(project[added].ordinate[0].real.max(), rel=1e-9)
    assert replayed(project)


@pytest.mark.parametrize(('preset', 'floor'), [
    ('free', {'floor': 'nasa_heavy'}), ('free', OWN_FLAT),
    ('nasa_protoflight', {'floor': 'gsfc_heavy'}),
    # its own floor may be the minimum of SMC-S-016 reduced for a heavy unit
    ('smc_protoqualification', OWN_FLAT), ('smc_qualification', OWN_FLAT),
    ('smc_qualification', {'floor': 'nasa_component'})])
def test_where_no_document_gives_the_order_a_person_states_it(project, preset, floor):
    added = with_margin_of(project, preset)
    given = {'specification': added, 'derivation': 'Record', **floor}
    steps = len(project['Record'].steps)
    with pytest.raises(ProtocolError, match='state the order of margin and floor'):
        make(project, FLOOR, **given)
    with pytest.raises(ProtocolError) as refusal:
        make(project, FLOOR, agent='helper', order='floor_first', **given)
    assert refusal.value.reason == 'person_only'
    assert len(project['Record'].steps) == steps
    floor_only = 0.01 * G2                  # each of these floors at 20 Hz
    margin = 10 ** (MARGINS[preset].decibels / 10 if preset in MARGINS else 0.3)
    for order, level in (('margin_first', floor_only), ('floor_first', floor_only * margin)):
        made, _ = make(project, FLOOR, order=order, **given)
        assert project[made].ordinate[0].real[0] == pytest.approx(level, rel=1e-9)
        step = last(project)
        assert step['chosen']['order']['by'] == 'person' and 'A person stated it' in step['note']
        assert not [each for each in step['presets'] if 'Order of' in each['name']]
    assert replayed(project)


def test_a_margin_after_a_floor_is_floor_first_or_refused(project):
    raised, _ = make(project, FLOOR, specification=low_profile(project), floor='nasa_heavy',
                     derivation='Record')
    given = {'specification': raised, 'derivation': 'Record'}
    added, _ = make(project, MARGIN, preset='nasa_qualification', **given)
    assert at_20(project, added) == pytest.approx(0.01 * 10 ** 0.3)
    step = last(project)
    assert step['params']['order'] == 'floor_first'
    assert 'stand at the floor plus the margin' in step['note']
    # protoflight's floor is not raised by its margin
    with pytest.raises(ProtocolError, match='Add the margin to Low, which is'):
        make(project, MARGIN, preset='nasa_protoflight', **given)
    with pytest.raises(ProtocolError, match='state the order'):
        make(project, MARGIN, preset='free', margin_db=2.0, reason='House rule', **given)
    make(project, MARGIN, preset='free', margin_db=2.0, reason='House rule', order='floor_first',
         **given)
    assert last(project)['chosen']['order']['by'] == 'person'
    # no decibels, no order
    make(project, MARGIN, preset='nasa_acceptance', **given)
    assert last(project)['params']['order'] == ''
    with pytest.raises(ProtocolError, match='clear it'):
        make(project, MARGIN, specification='Low', derivation='Record', preset='nasa_protoflight',
             order='floor_first')
    assert replayed(project)


def test_a_step_recorded_with_no_order_replays_as_it_was(project):
    """A record made before the order was asked for: the floor on the margin's level."""
    added = with_margin_of(project, 'nasa_qualification')
    made, _ = make(project, FLOOR, specification=added, floor='nasa_heavy', derivation='Record',
                   order='margin_first')
    after, _ = make(project, MARGIN, specification=made, preset='free', margin_db=1.0,
                    reason='House rule', order='floor_first', derivation='Record')
    assert at_20(project, after) == pytest.approx(0.01 * 10 ** 0.1)
    for step in project['Record'].steps:
        step['params'].pop('order', None)
        step['chosen'].pop('order', None)
    assert replayed(project)


def test_the_sheet_says_the_order_and_who_stated_it(project):
    from hertzforge.core.mission import ORDER_WORDS, orders_of
    from hertzforge.report import derivation as told

    added = with_margin_of(project, 'nasa_protoflight')
    make(project, FLOOR, specification=added, floor='nasa_heavy', derivation='Record')
    steps = project['Record'].steps
    assert orders_of(steps) == [(1, 'margin_first')]

    def row(steps, choices=()):
        stages = {stage: [{'step': k + 1, 'params': steps[k]['params'], 'made': [],
                           'operation': steps[k]['operation']}]
                  for k, stage in ((1, 'shape'), (0, 'margin_duration'))}
        return told._margin({'title': {'specification': None}, 'stages': stages, 'presets': [],
                             'choices': list(choices),
                             'defaults': [], 'orders': [
                                 {'step': k + 1, 'order': order} for k, order in orders_of(steps)]})
    assert row(steps).endswith(f'. Order: {ORDER_WORDS["margin_first"]}')
    assert row(steps, [{'step': 2, 'param': 'order', 'by': 'person'}]).endswith(
        ', stated by a person')
    # a step from before the order was recorded did the same
    steps[1]['params'].pop('order')
    assert ORDER_WORDS['margin_first'] in row(steps)


def test_a_breakpoint_with_no_level_is_said_to_be_left_out(project):
    levels = np.array([[0.02, 0.02, 0.0, 0.02, 0.02]], dtype=complex)
    for name, scale in (('High', 1.0), ('Under', 0.1)):
        project.add(name, Specification(
            np.array([20.0, 50.0, 100.0, 200.0, 2000.0]), levels * scale * G2,
            response_dof=['1Z+'], reference_dof=['1Z+'], ordinate_dim='acceleration**2/frequency'))
        views = run(project, FLOOR, specification=name, floor='nasa_heavy', derivation='Record')
        for said in (last(project)['note'], words(views)):
            assert f'{name}: ' in said and '1 line' in said and 'left out' in said


def test_the_end_of_a_floor_inside_the_profile_is_not_called_a_mistake(project):
    wide = project.add('Wide', written(np.array([10.0, 3000.0]), np.array([1e-3, 1e-3]) * G2))
    made, _ = make(project, FLOOR, specification=wide, floor='nasa_heavy', derivation='Record')
    (found,) = findings_of(last(project), 'profile_slope')
    assert found['measured'] == pytest.approx(240.0)       # 10 dB over 1/24 octave
    assert found['bands'] == [[pytest.approx(20.0 * 2 ** (-1 / 24)), 20.0],
                              [2000.0, pytest.approx(2000.0 * 2 ** (1 / 24))]]
    assert 'mistake' not in found['effect'] and 'peak' not in found['effect']
    assert 'the end of the workmanship floor inside the profile' in found['effect']
    # an edit elsewhere finds them again and knows them, beside one that was typed
    run(project, 'project.add_breakpoint', specification=made, frequency=300.0,
        derivation='Record')
    (found,) = findings_of(last(project), 'profile_slope')
    assert 'mistake' not in found['effect']
    row = int(np.argmin(np.abs(project[made].abscissa - 300.0))) + 1
    run(project, 'project.add_breakpoint', specification=made, frequency=310.0,
        derivation='Record')
    run(project, 'project.set_breakpoint', row=row, column='1Z+', value='50', specification=made,
        derivation='Record')
    (found,) = findings_of(last(project), 'profile_slope')
    assert 'typed by mistake' in found['effect'] and 'end of the workmanship' in found['effect']
    assert found['measure'].startswith('from 300 to 310 Hz')


def test_a_small_step_between_close_breakpoints_is_not_called_a_mistake():
    spec = written(np.array([20.0, 100.0, 100.01, 2000.0]), np.array([1.0, 1.0, 1.01, 1.01]))
    (found,) = rnd.steep('Close', spec, ps.STEEPEST_DB)
    assert found.measured == pytest.approx(299.5, abs=0.1)
    assert 'moves by 0.04 dB at most' in found.effect and 'close together' in found.effect
    assert 'mistake' not in found.effect


def test_where_the_floor_asks_nothing_is_said(project):
    wide = project.add('Wide', written(np.array([10.0, 3000.0]), np.array([1e-3, 1e-3]) * G2))
    _made, views = make(project, FLOOR, specification=wide, floor='nasa_heavy',
                        derivation='Record')
    said = 'The floor asks nothing from 10 to 20 Hz or from 2000 to 3000 Hz.'
    assert said in last(project)['note'] and said in words(views)


def test_shape_opens_on_a_limit_and_not_on_a_record_of_several(project):
    """The object a form opens on is one the operation takes."""
    from hertzforge.service import projects

    listed = {name: projects.verbs_of(project, name) for name in project}
    assert 'shape_profile' not in listed['Flight 1']
    limit, _ = make(project, rnd.COMBINE, source='Flight 1', more='Flight 2',
                    records='1', derivation='Record')
    assert 'shape_profile' in projects.verbs_of(project, limit)
    assert rnd.LIMIT.verb == 'shape_profile'
    with pytest.raises(ProtocolError, match='not one limit; take one over its records with '
                                            'Combine Sources'):
        rnd.LIMIT.check('Flight 1', [limit])


def test_the_line_over_the_limit_is_the_overshoot_wanted(project):
    limit, _ = make(project, rnd.COMBINE, source='Flight 1', more='Flight 2', records='1',
                    derivation='Record')
    views = run(project, SHAPE, max_breakpoints=12, limit=limit, max_overshoot_db=2.0, over_db=1.0)
    over = next(view for view in views if view.get('title') == 'Profile over the limit')
    line = next(each for each in over['series'] if each['role'] == 'tolerance')
    assert line['name'] == '2 dB wanted at most' and set(line['y']) == {2.0}


def test_a_name_issued_already_says_what_issuing_again_makes():
    from hertzforge.core.environment import Environment

    held = Environment.__new__(Environment)
    held.specifications = [{'name': 'Spec', 'event': 'Cruise', 'revisions': [
        {'revision': 'A', 'record': 'Record'}]}]
    held.name_is_free('Other')
    with pytest.raises(ValueError, match='Issuing again makes revision B of Spec: .*Next revision '
                                         'of.*another name with Rename'):
        held.name_is_free('Record')


def test_the_limit_worked_out_is_what_is_shaped_next_and_a_bare_record_is_said_to_be_one(project):
    views = run(project, 'project.field_limit', source='Flight 1', derivation='Record')
    (made,) = [each['name'] for each in last(project)['produced']]
    assert made == 'Flight 1 Limit' and project[made].num_records == 1
    assert made in words(views)
    limit = np.real(project[made].ordinate[0])
    assert np.all(limit >= np.real(project['Flight 1'].ordinate).mean(axis=0) * 0.99)
    views = run(project, SHAPE, limit=made, max_breakpoints=12, derivation='Record')
    assert 'as measured' not in words(views)
