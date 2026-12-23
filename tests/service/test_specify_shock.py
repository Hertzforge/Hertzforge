"""Shock events in the Specify workspace: each operation against the mathematics it wraps, the
step it leaves in the derivation, its replay, and what only a person may allow."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import shock_environment as se
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.data import (
    HARDWARE,
    SIM,
    ShockSpecification,
    TimeHistory,
    TransientSpecification,
)
from hertzforge.core.derivation import open_findings, replay
from hertzforge.core.environment import content_hash
from hertzforge.core.mission import Acceptance
from hertzforge.core.shocks import Shock
from hertzforge.core.signals import SignalSettings
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.io.spectrum_tables import srs_from_text
from hertzforge.report.derivation import derivation_blocks
from hertzforge.service import acting, agent_levels, projects
from hertzforge.service import ops_environment as env
from hertzforge.service.ops_specify_shock import OPERATIONS as SHOCK_OPERATIONS
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from .conftest import wire_views

OPS = {op.id: op for op in OPERATIONS}
G = 9.80665
RATE = 20480.0
WINDOWS = (Shock(0.2, 0.3), Shock(0.95, 0.3))
READ = {'source': 'Drop A', 'more': 'Drop B', 'per_octave': '12', 'low': 25.0, 'high': 2000.0}


def ring(peak, f=200.0, at=0.25, size=30720):
    """A decaying ring with no net velocity change, as the core's own tests make one."""
    t = np.arange(size) / RATE - at
    w = 2 * np.pi * f
    s = np.maximum(t, 0.0)
    speed = (t >= 0) * (1 - np.exp(-w * s)) * np.exp(-0.05 * w * s) * np.sin(w * s)
    a = np.gradient(speed, 1 / RATE)
    return a * peak / np.abs(a).max()


def record(level, label=HARDWARE, seed=0, change=None):
    """Two events on two channels over a little noise; `change` edits the values."""
    noise = np.random.default_rng(seed).standard_normal((2, 30720)) * 0.002 * G
    rows = noise + np.array([ring(level * a) + ring(level * b, at=1.0)
                             for a, b in ((100 * G, 90 * G), (80 * G, 110 * G))])
    if change is not None:
        change(rows)
    made = TimeHistory(np.arange(rows.shape[1]) / RATE, rows, response_dof=['1Z+', '2Z+'],
                       ordinate_dim=['acceleration'] * 2, ordinate_unit=['g'] * 2)
    made.source, made.shocks = label, WINDOWS
    return made


def clip(rows):
    rows[0, 5120:10240] = np.clip(rows[0, 5120:10240], -70 * G, 70 * G)


def shift(rows):
    rows[1, 5200:5700] += 20 * G


def gap(first, count, row=0):
    def change(rows):
        rows[row, first:first + count] = np.nan
    return change


def run(project, op_id, agent=None, **given):
    op = OPS[f'project.{op_id}']
    values = op.resolve(given, objects={name: projects.kind_of(obj)
                                        for name, obj in project.items()})
    return acting.running_as(agent, op.run, project, values)


def made_by(project, op_id, agent=None, **given):
    before = set(project)
    views = run(project, op_id, agent, **given)
    (added,) = set(project) - before
    return added, views


def service(a=None, b=None):
    p = Project('Service')
    p.add('Drop A', a or record(1.0))
    p.add('Drop B', b or record(1.3, seed=1))
    run(p, 'new_environment', name='Life')
    run(p, 'add_environment_event', event='Release', kind='shock', duration_s=0.02)
    for name in ('Drop A', 'Drop B'):
        run(p, 'add_environment_source', event='Release', source=name, source_class='field')
    run(p, 'start_derivation', event='Release', name='Record')
    return p


@pytest.fixture
def project():
    return service()


def core_events(project, names=('Drop A', 'Drop B'), **given):
    given = {'per_octave': 12, 'low': 25.0, 'high': 2000.0, **given}
    return [se.reduce_event(project[name], window, name=f'{name} event {k}', **given)
            for name in names for k, window in enumerate(project[name].shocks, 1)]


def shaped(project, derivation='Record', tolerance='MIL-STD-810H', **given):
    limit, _ = made_by(project, 'limit_shocks', **{**READ, 'statistic': 'envelope',
                                                   'derivation': derivation, **given})
    spec, _ = made_by(project, 'shape_shock', limit=limit, tolerance=tolerance, dof='1Z+',
                      derivation=derivation)
    return limit, spec


def found(views, title):
    return next(view for view in views if view['title'] == title)


def rows(view):
    return {row['label']: row for row in view['rows']}


def kinds(step):
    return {f['kind'] for entry in step['quality'] for f in entry.get('findings', ())}


def condition_in(error):
    """The condition a refusal says a person has to accept."""
    return str(error.value).split('"')[1]


def accept(project, finding, by='A. Reviewer', text='It was looked at'):
    run(project, 'accept_derivation_finding', derivation='Record', finding=finding, by=by,
        text=text)


# ---- screen --------------------------------------------------------------------------------


def test_the_descriptors_validate(validate):
    for op in SHOCK_OPERATIONS:
        validate(op.to_json(), 'operation')


def test_sound_shocks_screen_with_no_finding_and_leave_a_step(project, validate):
    views = run(project, 'screen_shocks', **READ, derivation='Record')
    wire_views(views, validate)
    assert found(views, 'Findings')['rows'] == []
    assert rows(found(views, 'Validity'))['Rejected']['value'] == '0 of 8 records'
    (step,) = project['Record'].steps
    assert (step['stage'], step['operation']) == ('screen', 'project.screen_shocks')
    assert [(e['name'], e['param']) for e in step['reads']] == [
        ('Drop A', 'source'), ('Drop B', 'more')]
    assert step['chosen']['per_octave'] == {'by': 'person'}
    assert step['chosen']['pyroshock'] == {'by': 'default'}
    assert step['quality'][0]['srs'] == {'q': 10.0, 'per_octave': 12, 'low': 25.0,
                                         'high': 2000.0}
    assert step['presets'][0]['reference'].startswith('MIL-STD-810H')


def _dead(rows):
    rows[0, :] = 0.0


def _held(rows):
    rows[0, 5120:5325] += 10 * G * np.sin(np.pi * np.arange(205) / 205)


def _loud(rows):
    rows[0] += np.random.default_rng(5).standard_normal(rows.shape[1]) * 6 * G


@pytest.mark.parametrize(('change', 'given', 'kind'), [
    (gap(6200, 8), {}, 'gap_in_pulse'), (_dead, {}, 'dead'), (clip, {}, 'flat_top'),
    (clip, {'full_scale': 70 * G}, 'clipped'), (None, {'full_scale': 103 * G}, 'near_range'),
    (shift, {}, None), (_held, {}, None), (_loud, {}, 'noise_floor')])
def test_each_fault_is_a_finding_with_its_size_and_its_actions(change, given, kind):
    """Whatever the core finds reaches the person and the record, no more and no less."""
    p = service(a=record(1.0, change=change))
    views = run(p, 'screen_shocks', **READ, **given, derivation='Record')
    core = core_events(p, full_scale=given.get('full_scale'))
    expected = [(f.record_name, f.channel_name, f.title) for e in core for f in e.findings]
    assert [tuple(row[:3]) for row in found(views, 'Findings')['rows']] == expected
    assert expected
    (step,) = p['Record'].steps
    assert kinds(step) == {f.kind for e in core for f in e.findings}
    if kind is not None:
        assert kind in kinds(step)
    for row in found(views, 'Findings')['rows']:
        assert row[6] and row[7], 'an effect and what is done by default'


def test_a_shift_and_a_held_velocity_and_a_one_sided_pulse_are_found():
    p = service(a=record(1.0, change=shift), b=record(1.0, change=_held))
    run(p, 'screen_shocks', **READ, derivation='Record')
    assert kinds(p['Record'].steps[0]) & {'zero_shift', 'net_velocity'}

    def half_sine(values):
        values[0] = 0.0
        values[0, 5120:5325] = 100 * G * np.sin(np.pi * np.arange(205) / 205)
    p = service(a=record(1.0, change=half_sine))
    run(p, 'screen_shocks', **READ, derivation='Record')
    assert {'net_velocity', 'polarity'} <= kinds(p['Record'].steps[0])
    # the event's own velocity change, stated, settles the first
    change = 100 * G * 2 / np.pi * 205 / RATE
    run(p, 'screen_shocks', **READ, derivation='Record', known_change=f'1Z+ {change}')
    first, second = p['Record'].steps
    assert [f['record_name'] for f in first['quality'][0]['findings']
            if f['kind'] == 'net_velocity'] == ['Drop A event 1']
    assert not any(f['kind'] == 'net_velocity' and f['record_name'] == 'Drop A event 1'
                   for f in second['quality'][0]['findings'])


def test_no_quiet_stretch_is_a_finding():
    a = record(1.0)
    a.shocks = (Shock(0.0, 0.5),)
    p = service(a=a)
    views = run(p, 'screen_shocks', **READ, derivation='Record')
    assert 'no_noise_reference' in kinds(p['Record'].steps[0])
    assert any('signal to noise' in row['value'] for row in found(views, 'Notes')['rows'])


def test_the_range_the_channel_table_states_is_the_one_used(project):
    """10 V on 70.1 g: the largest peak of Drop A's second channel, 110 g, is over it."""
    table = ChannelTable({'channel': [1, 2], 'node': ['1', '2'], 'direction': ['Z+', 'Z+'],
                          'channel_type': ['acceleration'] * 2, 'unit': ['g'] * 2,
                          'sensitivity': [100.0, 100.0], 'daq_range': [10.0, 10.0]})
    project.add('Channels', table)
    project.link('Drop A', 'Channels')
    given = {**READ, 'more': '', 'full_scale': 1e9}
    run(project, 'screen_shocks', **given, derivation='Record')
    expected = {f.kind for e in core_events(project, ('Drop A',), full_scale=100 * G)
                for f in e.findings}
    assert 'clipped' in expected or 'near_range' in expected
    assert kinds(project['Record'].steps[0]) == expected, 'the typed range does not stand in'
    views = run(project, 'screen_shocks', **{**READ, 'source': 'Drop B', 'more': ''})
    assert any('no range is stated for 1Z+, 2Z+' in row['value']
               for row in found(views, 'Notes')['rows'])


def test_a_record_with_no_marked_shock_or_a_channel_nobody_has_is_refused(project):
    with pytest.raises(ProtocolError, match='no acceleration channel is at 9X'):
        run(project, 'screen_shocks', **READ, dofs='9X+')
    with pytest.raises(ProtocolError, match='named twice'):
        run(project, 'screen_shocks', **{**READ, 'more': 'Drop A'})
    project['Drop A'].shocks = ()
    with pytest.raises(ProtocolError, match='no shocks marked'):
        run(project, 'screen_shocks', **READ)


def test_a_short_gap_away_from_the_peak_is_filled_on_a_copy(validate):
    p = service(a=record(1.0, change=gap(6200, 8)))
    before = np.array(p['Drop A'].ordinate)
    added, views = made_by(p, 'condition_shocks', source='Drop A',
                           salvage='Drop A event 1, 1Z+', derivation='Record')
    wire_views(views, validate)
    expected, _ = se.salvage(p['Drop A'], WINDOWS[0], '1Z+', None)
    np.testing.assert_array_equal(p[added].ordinate, expected.ordinate)
    np.testing.assert_array_equal(p['Drop A'].ordinate, before)
    assert p[added].shocks == WINDOWS and p[added].source == HARDWARE
    assert 'salvaged' in p[added].comment[0]
    (step,) = p['Record'].steps
    (repair,) = step['quality'][0]['repairs']
    assert (repair['kind'], repair['channel'], repair['samples']) == ('interpolate', '1Z+', 8)
    assert replay(p, p['Record'])['identical']
    with pytest.raises(ProtocolError, match='no gap in a pyroshock'):
        run(p, 'condition_shocks', source='Drop A', salvage='Drop A event 1, 1Z+',
            pyroshock=True)


def test_a_gap_at_the_peak_or_too_much_missing_is_not_filled():
    peak = int(np.argmax(np.abs(ring(1.0))))
    p = service(a=record(1.0, change=gap(peak - 4, 8)))
    with pytest.raises(ProtocolError, match='is not salvaged'):
        run(p, 'condition_shocks', source='Drop A', salvage='Drop A event 1, 1Z+')
    p = service(a=record(1.0, change=gap(6200, 8)))
    with pytest.raises(ProtocolError, match='is not salvaged'):
        run(p, 'condition_shocks', source='Drop A', salvage='Drop A event 1, 1Z+',
            most_missing=0.1)


def test_a_high_pass_is_held_to_its_ceiling_and_never_hides_a_zero_shift(project):
    added, _ = made_by(project, 'condition_shocks', source='Drop A', high_pass=2.0,
                       derivation='Record')
    assert not np.array_equal(project[added].ordinate, project['Drop A'].ordinate)
    assert {r['kind'] for r in project['Record'].steps[0]['quality'][0]['repairs']} \
        == {'high_pass'}
    ceiling = se.highest_high_pass(RATE / 10)
    with pytest.raises(ProtocolError, match='or lower'):
        run(project, 'condition_shocks', source='Drop A', high_pass=1.01 * ceiling)
    with pytest.raises(ProtocolError, match='name a gap'):
        run(project, 'condition_shocks', source='Drop A')

    def step_in_velocity(values):
        values[1, 6000:] += 5 * G
    p = service(a=record(1.0, change=step_in_velocity))
    assert any(f.kind == 'zero_shift' for e in core_events(p) for f in e.findings)
    with pytest.raises(ProtocolError, match='zero shift'):
        run(p, 'condition_shocks', source='Drop A', high_pass=1.0)


def test_what_is_suggested_says_why_and_applies_nothing(validate):
    p = service(a=record(1.0, change=clip), b=record(1.3, seed=1, change=gap(6200, 8)))
    before = list(p)
    given = {key: value for key, value in READ.items() if key != 'per_octave'}
    views = run(p, 'suggest_shock_settings', **given)
    wire_views(views, validate)
    said = {(row[0], row[1]): row[2] for row in views[0]['rows']}
    assert ('Frequency grid', '1/12 octave') in said
    assert ('High-pass, at most', '2 Hz') in said
    assert 'Flat top' in said['Leave out', 'Drop A event 1, 1Z+']
    assert ('Fill the gap, or leave out', 'Drop B event 1, 1Z+') in said
    assert all(said.values()) and list(p) == before


# ---- reduce and combine --------------------------------------------------------------------


def test_the_spectra_are_the_cores_and_a_rejected_one_is_left_out(validate):
    p = service(a=record(1.0, change=clip))
    before = set(p)
    views = run(p, 'reduce_shocks', **READ, derivation='Record')
    wire_views(views, validate)
    made = p['Drop A shock SRS']
    assert set(p) - before == {'Drop A shock SRS', 'Drop B shock SRS'}
    first, second = core_events(p, ('Drop A',))
    assert first.rejected == ['1Z+']
    np.testing.assert_array_equal(made.ordinate, np.vstack(
        [first.spectra['maximax'].ordinate[1], second.spectra['maximax'].ordinate]))
    assert (made.q, made.kind, made.source) == (10.0, 'maximax', HARDWARE)
    assert any('Drop A event 1, 1Z+ is not in the set: Flat top' in row['value']
               for row in found(views, 'Notes')['rows'])
    took = first.durations['2Z+']
    row = found(views, 'Events')['rows'][1]
    assert row[3] == f'{1e3 * took.concentrated:.4g}'
    assert p['Record'].steps[0]['stage'] == 'reduce'
    assert replay(p, p['Record'])['identical']


@pytest.mark.parametrize('given', [
    {'statistic': 'envelope'}, {'statistic': 'tolerance', 'coverage': 0.95, 'confidence': 0.5},
    {'statistic': 'mean_k', 'k': 1.0}, {'statistic': 'mean_k', 'k': 1.0, 'floor': 'SMC-S-016'},
    {'statistic': 'tolerance', 'sigma_db': 3.0}])
def test_the_limit_is_the_cores_with_its_floor_shown(project, validate, given):
    added, views = made_by(project, 'limit_shocks', **READ, **given, derivation='Record')
    wire_views(views, validate)
    core = se.limit_across(core_events(project), **{**given, 'floor': given.get('floor')})
    np.testing.assert_array_equal(project[added].ordinate[0], core.limit.levels)
    np.testing.assert_array_equal(project[added].abscissa, core.limit.frequencies)
    (step,) = project['Record'].steps
    assert step['stage'] == 'combine' and step['quality'][0]['used'] == [
        'Drop A event 1, 1Z+', 'Drop A event 1, 2Z+', 'Drop A event 2, 1Z+',
        'Drop A event 2, 2Z+']
    assert step['quality'][0]['floor_governs'] == [list(b) for b in core.floor_governs]
    assert step['quality'][0].get('over_mean_db') == (
        core.floor.over_mean_db if 'floor' in given else None)
    assert [entry['record'] for entry in step['quality']] == ['Drop A', 'Drop B']
    took = core_events(project)[0].durations['1Z+']
    assert step['quality'][0]['durations']['Drop A event 1, 1Z+'] == {
        'concentrated': took.concentrated, 'effective': took.effective}
    said = rows(found(views, 'Shock limit'))
    if 'floor' in given:
        assert core.floor_governs and said['Floor of SMC-S-016']['value'].startswith('governs ')
        assert 'SMC-S-016' in {each['name'] for each in step['presets']}
    else:
        assert said['Floor']['value'] == 'None asked for'
    notes = {row['value'] for view in views if view['title'] == 'Notes' for row in view['rows']}
    assert all(note[0].upper() + note[1:] in notes for note in core.notes)
    assert replay(project, project['Record'])['identical']


def test_a_record_left_out_by_choice_is_named(project):
    added, views = made_by(project, 'limit_shocks', **READ, statistic='envelope',
                           reject='Drop B event 1\nDrop B event 2, 2Z+')
    core = se.limit_across(core_events(project), 'envelope', reject=[
        ('Drop B event 1', '1Z+'), ('Drop B event 1', '2Z+'), ('Drop B event 2', '2Z+')])
    np.testing.assert_array_equal(project[added].ordinate[0], core.limit.levels)
    assert sum('rejected by choice' in row['value']
               for row in found(views, 'Notes')['rows']) == 3
    with pytest.raises(ProtocolError, match='there is no record'):
        run(project, 'limit_shocks', **READ, reject='Drop C event 1')


def test_a_rejected_record_is_used_only_by_a_persons_acceptance_by_name():
    p = service(a=record(1.0, change=clip))
    given = {**READ, 'statistic': 'envelope', 'restore': 'Drop A event 1, 1Z+'}
    with pytest.raises(ProtocolError, match='accept_derivation_finding'):
        run(p, 'limit_shocks', **given)
    with pytest.raises(ProtocolError, match='only when a person accepts') as error:
        run(p, 'limit_shocks', **given, derivation='Record')
    assert not p['Record'].steps, 'a refused step leaves nothing behind'
    with pytest.raises(ProtocolError, match='person\'s alone'):
        run(p, 'accept_derivation_finding', 'helper', derivation='Record',
            finding=condition_in(error), by='helper')
    accept(p, 'Use Drop A event 1, 1Z+ although rejected')
    with pytest.raises(ProtocolError, match='only when a person accepts'):
        run(p, 'limit_shocks', **given, derivation='Record')
    accept(p, condition_in(error), text='The flat is the article')
    added, views = made_by(p, 'limit_shocks', **given, derivation='Record')
    core = se.limit_across(core_events(p), 'envelope', restore=[('Drop A event 1', '1Z+')],
                           acceptance=Acceptance('A. Reviewer', 'The flat is the article'))
    np.testing.assert_array_equal(p[added].ordinate[0], core.limit.levels)
    assert any('accepted by A. Reviewer (The flat is the article)' in row['value']
               for row in found(views, 'Notes')['rows'])
    quality = p['Record'].steps[0]['quality'][0]
    assert quality['restored'] == ['Drop A event 1, 1Z+']
    # where an issue looks for what a person has still to settle
    assert quality['findings'] == [f.as_dict() for e in core_events(p, ('Drop A',))
                                   for f in e.findings]
    assert 'flat_top' in {f['kind'] for f in quality['findings']}
    # the shape works the limit out again, and the replay finds the acceptance in the record
    made_by(p, 'shape_shock', limit=added, tolerance='SMC-S-016', dof='1Z+',
            derivation='Record')
    assert replay(p, p['Record'])['identical']
    # an acceptance is of the record as it was
    p['Drop A'].ordinate[0, 7000] += 1.0
    with pytest.raises(ProtocolError, match='only when a person accepts'):
        run(p, 'limit_shocks', **given, derivation='Record')
    with pytest.raises(ProtocolError, match='is not rejected'):
        run(p, 'limit_shocks', **{**given, 'restore': 'Drop A event 1, 2Z+'},
            derivation='Record')


# ---- shape and margin ----------------------------------------------------------------------


@pytest.mark.parametrize('slope', ['playable', '6', '12', 'fitted'])
def test_the_shape_is_the_cores_over_the_limit(project, validate, slope):
    limit, _ = made_by(project, 'limit_shocks', **READ, statistic='envelope',
                       derivation='Record')
    added, views = made_by(project, 'shape_shock', limit=limit, slope=slope,
                           tolerance='NASA-STD-7003A', dof='1Z+', derivation='Record')
    wire_views(views, validate)
    core = se.limit_across(core_events(project), 'envelope')
    shapes = {'fitted': se.shape_srs(core)} | {f'{s:g}': se.shape_srs(core, s)
                                               for s in se.SLOPES}
    shape = shapes[slope] if slope in shapes else min(
        (shapes[f'{s:g}'] for s in se.SLOPES), key=lambda each: each.mean_overshoot_db)
    spec = shape.specification('NASA-STD-7003A', '1Z+')
    np.testing.assert_array_equal(project[added].ordinate, spec.ordinate)
    for key, band in spec.limits.items():
        np.testing.assert_array_equal(project[added].limits[key], band)
    said = rows(found(views, 'Shape'))
    assert said['Slope']['value'] == shape.slope
    assert said['Segments']['value'] <= 2
    assert said['Over the limit at most']['value'] == shape.overshoot_db.max()
    assert len(found(views, 'Against every record')['rows']) == 8
    assert {line['role'] for line in views[0]['series']} >= {'measured', 'limit', 'reference',
                                                            'tolerance'}
    step = project['Record'].steps[-1]
    assert step['stage'] == 'shape' and [e['name'] for e in step['reads']] == [
        limit, 'Drop A', 'Drop B']
    assert replay(project, project['Record'])['identical']


def test_a_severe_shock_says_its_pseudo_velocity():
    p = service(a=record(6.0), b=record(6.0, seed=1))
    _limit, spec = shaped(p)
    assert 'pseudo_velocity' in kinds(p['Record'].steps[-1])
    assert se.pseudo_velocity(p[spec])['findings']


def test_a_shape_rests_only_on_a_limit_that_can_be_made_again(project):
    limit, spec = shaped(project)
    with pytest.raises(ProtocolError, match='not made by Shock Limit'):
        run(project, 'reduce_shocks', **READ)
        run(project, 'shape_shock', limit='Drop A shock SRS', tolerance='SMC-S-016')
    project[limit].ordinate[0, 3] *= 1.01
    for op, given in (('shape_shock', {'limit': limit, 'tolerance': 'SMC-S-016'}),
                      ('margin_shock', {'specification': spec, 'margin_db': 3.0})):
        with pytest.raises(ProtocolError, match='is not what its records'):
            run(project, op, **given)


def test_a_renamed_source_still_makes_its_limit_again(project):
    limit, spec = shaped(project, derivation='', reject='Drop B event 1')
    project.rename('Drop B', 'Bay')
    project.rename(limit, 'Highest')
    added, _ = made_by(project, 'margin_shock', specification=spec, margin_db=3.0)
    assert project[added].ordinate[0, 0] == pytest.approx(
        project[spec].ordinate[0, 0] * 10 ** 0.15)


def test_a_margin_is_a_step_of_its_own_and_one_below_zero_takes_a_person(project, validate):
    _limit, spec = shaped(project)
    added, views = made_by(project, 'margin_shock', specification=spec, margin_db=3.0,
                           why='unit to unit', derivation='Record')
    wire_views(views, validate)
    np.testing.assert_allclose(project[added].ordinate,
                               project[spec].ordinate * 10 ** 0.15, rtol=1e-12)
    assert 'unit to unit' in project[added].comment[0]
    assert project['Record'].steps[-1]['stage'] == 'margin_duration'
    with pytest.raises(ProtocolError, match='changes nothing'):
        run(project, 'margin_shock', specification=added, margin_db=0.0)
    given = {'specification': added, 'margin_db': -2.0, 'derivation': 'Record'}
    with pytest.raises(ProtocolError, match='below zero is taken only') as error:
        run(project, 'margin_shock', **given)
    accept(project, condition_in(error))
    with pytest.raises(ProtocolError, match='below zero is taken only'):
        run(project, 'margin_shock', **{**given, 'margin_db': -3.0})
    lower, _ = made_by(project, 'margin_shock', **given)
    np.testing.assert_allclose(project[lower].ordinate,
                               project[spec].ordinate * 10 ** 0.05, rtol=1e-12)
    assert 'accepted by A. Reviewer' in project[lower].comment[0]
    assert replay(project, project['Record'])['identical']


# ---- hand-off ------------------------------------------------------------------------------


def test_a_pulse_meets_its_specification_and_says_its_peaks(project, validate):
    _limit, spec = shaped(project)
    core = se.limit_across(core_events(project), 'envelope')
    median = se.data_duration(core_events(project), core.used)['median']
    added, views = made_by(project, 'synthesize_shock_pulse', specification=spec,
                           sample_rate=RATE, derivation='Record')
    wire_views(views, validate)
    check = se.synthesize_pulse(project[spec], sample_rate=RATE, tolerance='MIL-STD-810H',
                                duration=median)
    np.testing.assert_array_equal(project[added].ordinate, check.synthesis.history.ordinate)
    said = rows(found(views, f'Pulse for {spec}, 1Z+'))
    reading = check.synthesis.channels[0].reading
    assert said['Peak acceleration']['value'] == np.abs(reading.acceleration).max()
    assert said['Peak velocity']['value'] == np.abs(reading.velocity).max()
    assert said['Peak displacement']['value'] == np.abs(reading.displacement).max()
    assert said['Effective duration of the data']['value'] == median
    assert 'tolerance' in {line['role'] for line in views[0]['series']}
    step = project['Record'].steps[-1]
    assert step['stage'] == 'check_issue'
    assert step['chosen']['hold_duration'] == {'by': 'default'}
    assert step['quality'][0]['pulse_peaks']['1Z+']['velocity'] == np.abs(
        reading.velocity).max()
    assert replay(project, project['Record'])['identical']
    # it is the signal Generate Signal makes, so it is recomputed as one
    before = np.array(project[added].ordinate)
    project.refresh(added)
    np.testing.assert_array_equal(project[added].ordinate, before)


def test_holding_the_duration_shows_its_price(project):
    _limit, spec = shaped(project)
    given = {'specification': spec, 'sample_rate': RATE, 'duration': 0.012}
    added, views = made_by(project, 'synthesize_shock_pulse', **given, hold_duration=True,
                           duration_low=70.0, duration_high=130.0, crest=4.0)
    check = se.synthesize_pulse(project[spec], sample_rate=RATE, tolerance='MIL-STD-810H',
                                duration=0.012, duration_range=(0.7, 1.3), crest=4.0,
                                hold_duration=True)
    np.testing.assert_array_equal(project[added].ordinate, check.synthesis.history.ordinate)
    plain = se.synthesize_pulse(project[spec], sample_rate=RATE, tolerance='MIL-STD-810H',
                                duration=0.012)
    said = rows(found(views, f'Pulse for {spec}, 1Z+'))
    assert said['Peak velocity without the hold']['value'] == np.abs(
        plain.synthesis.channels[0].reading.velocity).max()
    assert said['Effective duration TE']['value'] == check.duration['1Z+']['concentrated']
    notes = [row['value'] for view in views if view['title'] == 'Notes' for row in view['rows']]
    shortfalls = check.synthesis.channels[0].shortfalls()
    assert all(any(each in note for note in notes) for each in shortfalls)
    before = np.array(project[added].ordinate)
    project.refresh(added)
    np.testing.assert_array_equal(project[added].ordinate, before)


def test_a_specification_from_elsewhere_says_its_tolerance_and_duration(project):
    project.add('Typed', ShockSpecification.from_breakpoints(
        [50.0, 400.0, 2000.0], [20.0, 100.0, 100.0], '1Z+', ordinate_unit='g', per_octave=6,
        warning=(-1.5, 3.0), abort=(-3.0, 6.0)))
    with pytest.raises(ProtocolError, match='say its tolerance'):
        run(project, 'synthesize_shock_pulse', specification='Typed')
    run(project, 'synthesize_shock_pulse', specification='Typed', tolerance='MIL-STD-810H',
        duration=0.01)


def test_the_served_synthesis_is_as_it_was_until_a_duration_is_given(project):
    """The option of `project.srs_synthesis` and of `SignalSettings` changes nothing unset."""
    settings = SignalSettings(kind='srs', sample_rate=RATE)
    assert settings.held() == {}
    assert not {'held_duration', 'duration_range', 'crest'} & set(settings.to_dict())
    assert SignalSettings.from_dict(settings.to_dict()) == settings
    held = SignalSettings(kind='srs', held_duration=0.012, duration_range=(0.7, 1.3), crest=4.0)
    assert SignalSettings.from_dict(held.to_dict()) == held
    _limit, spec = shaped(project)
    from hertzforge.core.shock_synthesis import synthesize

    given = {'requirement': spec, 'sample_rate': RATE}
    plain, views = made_by(project, 'srs_synthesis', **given)
    np.testing.assert_array_equal(project[plain].ordinate, synthesize(
        project[spec], sample_rate=RATE).history.ordinate)
    assert 'held_duration' not in project.provenance[plain]['params']
    assert not any(row['label'] == 'Effective duration' for row in views[-1]['rows'])
    added, views = made_by(project, 'srs_synthesis', **given, held_duration=0.012)
    np.testing.assert_array_equal(project[added].ordinate, synthesize(
        project[spec], sample_rate=RATE, duration=0.012).history.ordinate)
    assert project.provenance[added]['params']['held_duration'] == 0.012
    assert 'Effective duration' in rows(views[-1])


def test_a_measured_pulse_is_replicated_unscaled(project, validate):
    added, views = made_by(project, 'replicate_shock', source='Drop A', event=2,
                           high_pass=1.0, derivation='Record')
    wire_views(views, validate)
    core = se.replicate(project['Drop A'], WINDOWS[1], high_pass=1.0)
    assert isinstance(project[added], TransientSpecification)
    np.testing.assert_array_equal(project[added].ordinate, core.specification.ordinate)
    assert rows(found(views, 'Replication of Drop A event 2'))['Scale']['value'] == 'none'
    step = project['Record'].steps[0]
    assert step['stage'] == 'check_issue' and step['note'] == 'Nothing was scaled'
    assert {r['kind'] for r in step['quality'][0]['repairs']} == {'taper', 'high_pass'}
    assert step['quality'][0]['taper_s'] == core.taper
    assert replay(project, project['Record'])['identical']
    with pytest.raises(ProtocolError, match='or lower'):
        run(project, 'replicate_shock', source='Drop A', high_pass=5.0)
    with pytest.raises(ProtocolError, match='there is no event 3'):
        run(project, 'replicate_shock', source='Drop A', event=3)


def test_a_clipped_pulse_is_replicated_only_by_a_persons_acceptance():
    p = service(a=record(1.0, change=clip))
    given = {'source': 'Drop A', 'full_scale': 70 * G, 'derivation': 'Record'}
    with pytest.raises(ProtocolError, match='is clipped') as error:
        run(p, 'replicate_shock', **given)
    accept(p, condition_in(error))
    added, views = made_by(p, 'replicate_shock', **given)
    assert 'accepted by A. Reviewer' in p[added].comment[0]
    assert 'clipped' in kinds(p['Record'].steps[0])
    assert 'accepted by A. Reviewer' in p['Record'].steps[0]['note']
    assert found(views, 'Findings')['rows']
    assert replay(p, p['Record'])['identical']


# ---- what holds for all of them ------------------------------------------------------------


def test_a_replay_fails_when_a_source_changed(project):
    shaped(project)
    assert replay(project, project['Record'])['identical']
    project['Drop B'].ordinate[1] *= 1.05
    assert not replay(project, project['Record'])['matches']


def test_what_a_simulated_record_gives_is_simulated():
    p = service(b=record(1.3, SIM, seed=1))
    _limit, spec = shaped(p)
    pulse, _ = made_by(p, 'synthesize_shock_pulse', specification=spec, sample_rate=RATE)
    waveform, _ = made_by(p, 'replicate_shock', source='Drop B')
    margin, _ = made_by(p, 'margin_shock', specification=spec, margin_db=1.0)
    copied, _ = made_by(p, 'condition_shocks', source='Drop B', high_pass=1.0)
    assert {p[name].source for name in (_limit, spec, pulse, waveform, margin, copied)} == {SIM}
    p = service()
    limit, spec = shaped(p)
    assert (p[limit].source, p[spec].source) == (HARDWARE, HARDWARE)
    p = service(b=record(1.3, None, seed=1))
    limit, spec = shaped(p)
    assert (p[limit].source, p[spec].source) == (None, None)


def test_an_agents_choices_are_its_own_and_it_needs_the_level(project):
    run(project, 'screen_shocks', 'helper', **READ, derivation='Record')
    step = project['Record'].steps[0]
    assert step['chosen']['per_octave'] == {'by': 'agent', 'name': 'helper'}
    for op in SHOCK_OPERATIONS:
        assert agent_levels.OPERATIONS[op.id] == agent_levels.PLAN
        with pytest.raises(ProtocolError):
            agent_levels.admit(agent_levels.OBSERVE, 'helper', 'op.run',
                               {'op': op.id, 'params': {}})
        assert not {'acceptance', 'accepted', 'by'} & {param.name for param in op.params}, \
            'who accepted is read from the record, never sent'


def test_an_issued_derivation_takes_no_more_and_its_specification_stays(project):
    _limit, spec = shaped(project)
    run(project, 'issue_derivation', derivation='Record', specification=spec, by='A. Reviewer')
    held = np.array(project[spec].ordinate)
    with pytest.raises(ProtocolError, match='takes no more'):
        run(project, 'screen_shocks', **READ, derivation='Record')
    added, _ = made_by(project, 'margin_shock', specification=spec, margin_db=3.0)
    assert added != spec
    np.testing.assert_array_equal(project[spec].ordinate, held)


def test_a_preview_reads_what_the_operation_does_and_changes_nothing(project, monkeypatch):
    import asyncio

    from hertzforge.service.server import Connection, Service

    limit, spec = shaped(project)
    connection = Connection(Service(workers=1), None)
    connection.project = projects.OpenProject(project)

    async def still(_op):
        return None

    monkeypatch.setattr(connection, 'heartbeat', still)
    before, steps = list(project), len(project['Record'].steps)
    cases = [('limit_shocks', {**READ, 'statistic': 'envelope', 'derivation': 'Record'}),
             ('reduce_shocks', READ),
             ('shape_shock', {'limit': limit, 'tolerance': 'SMC-S-016', 'dof': '1Z+'}),
             ('margin_shock', {'specification': spec, 'margin_db': 3.0}),
             ('synthesize_shock_pulse', {'specification': spec, 'sample_rate': RATE}),
             ('replicate_shock', {'source': 'Drop A'}),
             ('condition_shocks', {'source': 'Drop A', 'high_pass': 1.0})]
    try:
        for op, params in cases:
            views = asyncio.run(connection.project_op(
                {'op': f'project.{op}', 'params': params, 'preview': True}))['views']
            assert any(row['label'] == 'Would add' for view in views
                       if view['view'] == 'reading' for row in view['rows']), op
    finally:
        connection.service.close()
    assert list(project) == before and len(project['Record'].steps) == steps


def test_each_is_offered_at_its_stage_for_a_shock_alone():
    at = {op: stage for stage, offered in env.STAGE_OPERATIONS.items() for op, kinds in offered
          if kinds == ('shock',) and op != 'project.issue_to_srs'}   # `ops_specify_issue`'s
    assert at == {
        'project.suggest_shock_settings': 'screen', 'project.screen_shocks': 'screen',
        'project.condition_shocks': 'screen', 'project.reduce_shocks': 'reduce',
        'project.limit_shocks': 'combine', 'project.shape_shock': 'shape',
        'project.margin_shock': 'margin_duration',
        'project.synthesize_shock_pulse': 'check_issue',
        'project.replicate_shock': 'check_issue'}
    assert set(at) == {op.id for op in SHOCK_OPERATIONS}


# ---- what holds an issue -------------------------------------------------------------------


def waits(p, spec):
    """What still holds the issue of a specification."""
    record, life = p['Record'], p['Life']
    return {each.finding for each in open_findings(p, record, life, life.event('Release'), spec)
            if each.severity == 'blocks'}


def test_leaving_a_record_out_settles_what_was_found_of_it():
    p = service(a=record(1.0, change=clip))
    run(p, 'screen_shocks', **READ, derivation='Record')
    _limit, spec = shaped(p)
    held = waits(p, spec)
    assert held and all('Drop A event 1, 1Z+' in each for each in held), \
        'it was not used, and nobody said so'
    # a finding on another record is not settled by it, nor is this one by leaving that out
    _limit, spec = shaped(p, reject='Drop B event 1')
    assert waits(p, spec) == held
    _limit, spec = shaped(p, reject='Drop A event 1, 1Z+')
    step = p['Record'].steps[-2]
    assert step['quality'][0]['left_out'] == ['Drop A event 1, 1Z+']
    assert step['chosen']['reject'] == {'by': 'person'} and step['at']
    assert waits(p, spec) == set()
    run(p, 'issue_derivation', derivation='Record', specification=spec, by='A. Person')
    told = '\n'.join(b['text'] for b in derivation_blocks(p) if b['kind'] == 'text')
    blocking = [line for line in told.split('\n') if ', blocks issue: ' in line]
    assert blocking and all('its record was left out by a person, ' in line for line in blocking)


def test_it_is_the_limit_a_specification_rests_on_that_leaves_a_record_out():
    p = service(b=record(0.5, seed=1))
    given = {'full_scale': 103 * G}
    _limit, used = shaped(p, **given)
    held = waits(p, used)
    assert held and all('Drop A event 1, 1Z+' in each for each in held)
    _limit, without = shaped(p, **given, reject='Drop A event 1, 1Z+')
    assert waits(p, without) == set() and waits(p, used) == held


def test_restoring_a_record_is_one_act():
    p = service(a=record(1.0, change=clip))
    run(p, 'screen_shocks', **READ, derivation='Record')
    given = {**READ, 'statistic': 'envelope', 'restore': 'Drop A event 1, 1Z+'}
    with pytest.raises(ProtocolError, match='only when a person accepts') as error:
        run(p, 'limit_shocks', **given, derivation='Record')
    named = condition_in(error)
    blocking = {SpecifyFinding.from_dict(f).title
                for f in p['Record'].steps[0]['quality'][0]['findings']
                if f['severity'] == 'blocks' and f['channel_name'] == '1Z+'}
    assert blocking and all(each in named for each in blocking), 'it names what is accepted'
    accept(p, named)
    _limit, spec = shaped(p, restore='Drop A event 1, 1Z+')
    assert len(p['Record'].acceptances) == 1 and waits(p, spec) == set()
    run(p, 'issue_derivation', derivation='Record', specification=spec, by='A. Person')


def test_a_restored_record_that_changed_is_accepted_again():
    p = service(a=record(1.0, change=clip))
    given = {**READ, 'statistic': 'envelope', 'restore': 'Drop A event 1, 1Z+'}
    with pytest.raises(ProtocolError) as error:
        run(p, 'limit_shocks', **given, derivation='Record')
    accept(p, condition_in(error))
    _limit, spec = shaped(p, restore='Drop A event 1, 1Z+')
    p['Drop A'].ordinate[0, 7000] += 1.0
    run(p, 'screen_shocks', **READ, derivation='Record')
    assert any('Flat top at the peak (Drop A event 1, 1Z+)' in each for each in waits(p, spec))


def test_what_a_step_made_is_made_again_by_its_step(project):
    """Recompute reads one source; a limit reads every record, so it is refused in words."""
    run(project, 'reduce_shocks', **READ, derivation='Record')
    limit, spec = shaped(project)
    margined, _ = made_by(project, 'margin_shock', specification=spec, margin_db=3.0,
                          why='stated', derivation='Record')
    for name, step in (('Drop A shock SRS', 1), (limit, 2), (spec, 3), (margined, 4)):
        before = content_hash(project[name])
        with pytest.raises(ValueError, match=f"what step {step} of 'Record' made"):
            project.refresh(name)
        assert content_hash(project[name]) == before
    alone, _ = made_by(project, 'limit_shocks', **READ, statistic='envelope')
    with pytest.raises(ValueError, match='made again by the operation that made it'):
        project.refresh(alone)
    run(project, 'issue_derivation', derivation='Record', specification=margined, by='A. Person')
    with pytest.raises(ValueError, match='does not change'):
        project.refresh(margined)


def with_table(project, level=400.0, q=10.0, listed='table', **given):
    """A level handed down as a table, over the measured events from 100 Hz up."""
    made = srs_from_text(f'Frequency (Hz), SRS (g)\n50, {level / 8}\n400, {level}\n1500, {level}',
                         dof='1Z+', q=q, **given)
    project.add('Old Levels', made)
    if listed:
        run(project, 'add_environment_source', event='Release', source='Old Levels',
            source_class=listed)


TABLED = {**READ, 'table': 'Old Levels', 'statistic': 'envelope', 'derivation': 'Record'}


def test_a_limit_takes_a_table_beside_the_measured_events(project):
    with_table(project)
    alone, _ = made_by(project, 'limit_shocks', **READ, statistic='envelope')
    name, views = made_by(project, 'limit_shocks', **TABLED)
    limit, bare = project[name], project[alone]
    # the band is what the table reaches, and the lines are the measured events' own
    assert limit.abscissa[0] >= 50.0 and limit.abscissa[-1] <= 1500.0
    at = np.isin(bare.abscissa, limit.abscissa)
    assert at.sum() == limit.abscissa.size
    table = 400.0 * G * np.minimum(limit.abscissa / 400.0, 1.0)
    assert limit.ordinate[0] == pytest.approx(np.maximum(bare.ordinate[0][at], table), rel=1e-6)
    assert (limit.ordinate[0] > bare.ordinate[0][at] * 1.01).any()
    step = project['Record'].steps[-1]
    entry = next(each for each in step['quality'] if each['record'] == 'Old Levels')
    said = ' '.join(entry['notes'])
    assert 'validity' in said and 'duration' in said and 'population' in said
    assert entry['used'] == ['Old Levels, 1Z+'] and not entry['findings']
    assert entry['durations'] == {}
    read = next(each for each in step['reads'] if each['name'] == 'Old Levels')
    assert read['class'] == 'table' and read['inherited']
    assert [row[2] for row in found(views, 'Events')['rows'] if row[0] == 'Old Levels'] \
        == ['Not known']
    # the durations are the measured events' alone
    want = se.data_duration(core_events(project))
    assert rows(found(views, 'Shock limit'))['Longest']['value'] == pytest.approx(want['longest'])


def test_a_specification_over_a_table_is_shaped_checked_replayed_and_renamed(project):
    with_table(project)
    limit, _ = made_by(project, 'limit_shocks', **TABLED)
    spec, views = made_by(project, 'shape_shock', limit=limit, tolerance='MIL-STD-810H',
                          dof='1Z+', derivation='Record')
    judged = next(row for row in found(views, 'Against every record')['rows']
                  if row[0] == 'Old Levels')
    assert judged[2] == 'Not known' and judged[4] == '0'
    assert replay(project, project['Record'])['identical']
    project.rename('Old Levels', 'Handed Down')
    run(project, 'synthesize_shock_pulse', specification=spec, sample_rate=20480.0)


def test_a_table_is_left_out_by_name_and_does_not_stand_alone(project):
    with_table(project)
    name, _ = made_by(project, 'limit_shocks', **{**TABLED, 'reject': 'Old Levels, 1Z+'})
    bare, _ = made_by(project, 'limit_shocks', **READ, statistic='envelope')
    assert project[name].ordinate[0] == pytest.approx(project[bare].ordinate[0])
    everything = '\n'.join(f'Drop {a} event {k}' for a in 'AB' for k in (1, 2))
    before = set(project), len(project['Record'].steps)
    with pytest.raises(ProtocolError, match='only the table is left'):
        run(project, 'limit_shocks', **{**TABLED, 'reject': everything})
    assert (set(project), len(project['Record'].steps)) == before


def test_what_is_not_a_table_or_is_another_curve_is_refused(project):
    with_table(project, q=50.0)
    with pytest.raises(ProtocolError, match='Q = 50'):
        run(project, 'limit_shocks', **TABLED)
    _limit, spec = shaped(project)
    # its own records would be counted twice, and so would a copy's
    project.duplicate(spec)
    for name in (spec, f'{spec} copy'):
        with pytest.raises(ProtocolError, match='was not read from a table'):
            run(project, 'limit_shocks', **{**TABLED, 'table': name})


def test_a_table_listed_as_another_class_is_refused(project):
    with_table(project, listed='field')
    with pytest.raises(ProtocolError, match='list it as one'):
        run(project, 'limit_shocks', **TABLED)
