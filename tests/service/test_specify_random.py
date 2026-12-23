"""Combining the sources of a random event, shaping a profile over the limit and adding a margin,
each a step of a derivation; and the edits in place that record themselves in one."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import field_limit as fl
from hertzforge.core import profile_shape as ps
from hertzforge.core.data import HARDWARE, SIM, Psd, Srs
from hertzforge.core.derivation import being_replayed
from hertzforge.core.environment import content_hash
from hertzforge.core.mission import MARGINS
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.service import acting, agent_levels, projects
from hertzforge.service import ops_specify_random as rnd
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from .conftest import wire_views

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
    psd = Psd(LINES, 10 ** (db / 10), response_dof=['1Z+'] * count,
              ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    psd.source = label
    return psd


def run(project, op_id, agent=None, **given):
    op = OPS[op_id]
    values = op.resolve(given, objects={n: projects.kind_of(obj) for n, obj in project.items()})
    return acting.running_as(agent, op.run, project, values)


def make(project, op_id, agent=None, **given):
    """(the object an operation added, its views)."""
    before = set(project)
    if OPS[op_id].commits:
        given = {'keep': True, **given}
    views = run(project, op_id, agent, **given)
    added = set(project) - before
    return (added.pop() if added else None), views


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
    return make(project, SHAPE, agent, limit=limit, derivation='Record', **given)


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
    # a change to the event since is no change to the step
    run(project, 'project.remove_environment_source', event='Cruise', name='Model')
    assert replayed(project)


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
    mixed, views = combine(project, more='Flight 2\nModel')
    assert project[measured].source == HARDWARE and project[mixed].source == SIM
    assert 'Model is not listed as a source of Cruise' in words(views)
    profile, _ = make(project, SHAPE, limit=mixed, derivation='Record')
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
    with pytest.raises(ProtocolError, match='name the DOF'):
        combine(project, more='Elsewhere')
    added, _ = combine(project, more='Elsewhere', dof='5Z+')
    assert list(project[added].response_dof) == ['5Z+']


def test_derive_combines_sources_the_same_way(project):
    """One path: a derived specification rests on the limit Combine Sources gives."""
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='model', weight=0.5, uncertainty_db=3.0)
    limit, _ = combine(project, more='Flight 2\nModel')
    combined = last(project)
    added, _ = make(project, DERIVE, source='Flight 1', more='Flight 2\nModel',
                    derivation='Record')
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
    views = run(project, SHAPE, limit=limit, derivation='Record')
    wire_views(views, validate)
    assert [s['role'] for s in views[0]['series']] == ['measured'] * 6 + ['limit', 'reference']
    assert list(project) == before and len(project['Record'].steps) == 1


def test_only_a_limit_is_shaped(project):
    with pytest.raises(ProtocolError, match='Combine Sources'):
        run(project, SHAPE, limit='Flight 1')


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
    limit, profile = 'Flight 1 Limit', 'Flight 1 Limit Profile'
    combining = {'source': 'Flight 1', 'more': 'Flight 2', 'derivation': 'Record'}
    shaping = {'limit': limit, 'derivation': 'Record'}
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
    with pytest.raises(ProtocolError, match='already carries nasa_qualification'):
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
        DERIVE: {'source': 'Flight 1', 'margin_db': -3.0}}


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
    said = SpecifyFinding.from_dict(found).describe()
    assert said == f'{accept["finding"]}. {found["effect"]}' and found['person_only']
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
    assert last(project)['note'] == f'{profile}: raised by up to 2 dB.'
    run(project, 'project.set_band_edge', specification=profile, decibels=4.0,
        derivation='Record')
    assert last(project)['note'] == f'{profile}: its levels were not changed.'


def test_a_profile_edited_below_its_limit_is_a_finding_to_look_at(project):
    profile, _ = shaped(project)
    edit = {'specification': profile, 'derivation': 'Record'}
    run(project, 'project.scale_specification', decibels=2.0, **edit)
    assert kinds(last(project)) == []
    top = float(np.max(project[profile].ordinate.real))
    row = int(np.argmax(project[profile].ordinate[0].real)) + 1
    run(project, 'project.set_breakpoint', row=row, column='1Z+',
        value=f'{top / 100.0:g}', **edit)
    (found,) = [f for e in last(project)['quality'] for f in e.get('findings', ())]
    assert (found['kind'], found['severity']) == ('profile_under_limit', 'look')
    assert 10.0 < found['measured'] < 20.0 and found['unit'] == 'dB'
    said = run(project, 'project.open_findings', derivation='Record')
    assert 'Profile below its limit' in words(said)
    run(project, 'project.issue_derivation', derivation='Record', specification=profile,
        by='A. Person')


def test_a_profile_is_recomputed_as_it_was_and_the_rest_by_their_steps(project):
    limit, _ = combine(project)
    profile, _ = make(project, SHAPE, limit=limit, derivation='Record')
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


@pytest.mark.parametrize(('op_id', 'stage'), [('project.field_limit', 'combine'),
                                              ('project.fatigue', 'margin_duration')])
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


def test_a_limit_read_without_the_events_uncertainty_says_so(project):
    run(project, 'project.add_environment_source', event='Cruise', source='Model',
        source_class='model', uncertainty_db=3.0)
    views = run(project, 'project.field_limit', source='Model', derivation='Record')
    assert 'are not in this reading' in words(views)
    assert 'are not in this reading' in str(last(project)['quality'])


# ---- what is refused, and who may ask -------------------------------------------------------


def test_a_changed_source_fails_the_replay(project):
    profile, _ = shaped(project)
    make(project, MARGIN, specification=profile, preset='smc_qualification', derivation='Record')
    assert replayed(project)
    project['Flight 2'].ordinate[:] *= 2.0
    assert not replayed(project)


def test_an_issued_specification_and_its_record_take_no_more(project):
    profile, _ = shaped(project)
    run(project, 'project.issue_derivation', derivation='Record', specification=profile,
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
                 lambda: make(project, SHAPE, limit='Flight 1 Limit', derivation='Record'),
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
