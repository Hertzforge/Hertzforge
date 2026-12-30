"""Shock events in the Specify workspace: each operation against the mathematics it wraps, the
step it leaves in the derivation, its replay, and what only a person may allow."""

from __future__ import annotations

import re
from collections import Counter

import numpy as np
import pytest
from issue_checks import accept_no_check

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
from hertzforge.core.derivation import findings, open_findings, replay
from hertzforge.core.environment import content_hash
from hertzforge.core.mission import Acceptance
from hertzforge.core.shocks import Shock
from hertzforge.core.signals import SignalSettings
from hertzforge.core.specify_findings import KINDS, SpecifyFinding
from hertzforge.io.spectrum_tables import srs_from_text
from hertzforge.report.derivation import derivation_blocks
from hertzforge.service import acting, agent_levels, projects
from hertzforge.service import ops_environment as env
from hertzforge.service.ops_specify_shock import OPERATIONS as SHOCK_OPERATIONS
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from .conftest import wire_views
from .specify_requests import made_since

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
    before = dict(project)
    views = run(project, op_id, agent, **given)
    (added,) = made_since(project, before)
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
    (step,) = p['Record'].steps
    assert [(f['record_name'], f['channel_name'], SpecifyFinding.from_dict(f).title)
            for entry in step['quality'] for f in entry.get('findings', ())] == expected
    assert expected
    shown = Counter()
    for row in found(views, 'Findings')['rows']:               # those alike are one row
        shown[row[2]] += int(row[-1])
    assert shown == Counter(title for _event, _channel, title in expected)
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
    (second,), (replaced,) = p['Record'].steps, p['Record'].history
    first = replaced['step']
    assert [f['record_name'] for f in first['quality'][0]['findings']
            if f['kind'] == 'net_velocity'] == ['Drop A event 1']
    assert not any(f['kind'] == 'net_velocity' and f['record_name'] == 'Drop A event 1'
                   for f in second['quality'][0]['findings'])


def test_a_velocity_accepted_lets_its_record_be_used():
    """Every record is rejected for a velocity that does not come back; a person who accepts each
    says that the event had it, and what comes after uses the records and says so."""
    def held(rows):
        _held(rows)
        rows[1] = rows[0]
        rows[:, 10240:] = 0.0

    a = record(1.0, change=held)
    a.shocks = WINDOWS[:1]
    p = service(a=a)
    given = {**READ, 'more': '', 'derivation': 'Record'}
    run(p, 'screen_shocks', **given)
    rejecting = [SpecifyFinding.from_dict(f) for f in p['Record'].steps[0]['quality'][0]['findings']
                 if f['default_action'] == 'reject_channel']
    assert [f.kind for f in rejecting] == ['net_velocity'] * 2
    with pytest.raises(ProtocolError, match='every record is rejected.* or accept each finding'):
        run(p, 'reduce_shocks', **given)
    accept(p, rejecting[0].name)
    added, _ = made_by(p, 'reduce_shocks', **given)
    assert list(p[added].response_dof) == ['1Z+'], 'the one nobody accepted stays out'
    accept(p, rejecting[1].name)
    added, _ = made_by(p, 'limit_shocks', **{**given, 'statistic': 'envelope'})
    assert 'accepted by A. Reviewer' in str(p['Record'].steps[-1]) + str(p[added].comment)
    run(p, 'shape_shock', limit=added, tolerance='MIL-STD-810H', dof='1Z+', derivation='Record')
    assert replay(p, p['Record'])['identical']


def test_a_flat_top_accepted_lets_its_record_be_used_without_being_named_again():
    """What rejects the record is accepted by its name once: the spectra, the limit and what is
    made of it use the record from then on, and nothing else has to be typed."""
    a = record(1.0, change=clip)
    a.shocks = WINDOWS[:1]
    p = service(a=a)
    given = {**READ, 'more': '', 'dofs': '1Z+', 'derivation': 'Record'}
    run(p, 'screen_shocks', **given)
    rejecting = [f for f in p['Record'].steps[0]['quality'][0]['findings']
                 if f['default_action'] == 'reject_channel']
    assert {f['kind'] for f in rejecting} == {'flat_top', 'net_velocity'}
    way = 'every record is rejected.*Where a record is right as it is, accept its Flat top at the peak'
    with pytest.raises(ProtocolError, match=way) as error:
        run(p, 'reduce_shocks', **given)
    assert error.value.detail['param'] == 'known_change'
    with pytest.raises(ProtocolError, match=way) as error:
        run(p, 'limit_shocks', **given, statistic='envelope')
    assert error.value.detail['param'] == 'restore'
    names = {SpecifyFinding.from_dict(f).name for f in rejecting}
    *most, velocity = sorted(names, key=lambda name: 'Velocity' in name)
    for name in most:
        accept(p, name)
    with pytest.raises(ProtocolError, match='every record is rejected.*Velocity') as error:
        run(p, 'reduce_shocks', **given)
    assert 'still left out for Velocity' in str(error.value) or 'Flat top' not in str(error.value)
    accept(p, velocity)
    added, _ = made_by(p, 'reduce_shocks', **given)
    assert list(p[added].response_dof) == ['1Z+']
    # named as well, as it had to be before, it is the same limit
    limits = [made_by(p, 'limit_shocks', **given, statistic='envelope', restore=each)[0]
              for each in ('', 'Drop A event 1, 1Z+')]
    np.testing.assert_array_equal(p[limits[0]].ordinate, p[limits[-1]].ordinate)
    assert 'used as it is, "Flat top at the peak" accepted by A. Reviewer' in str(
        p['Record'].steps[-1])
    run(p, 'shape_shock', limit=limits[-1], tolerance='MIL-STD-810H', dof='1Z+',
        derivation='Record')
    assert replay(p, p['Record'])['identical']


def test_a_band_with_one_end_typed_takes_the_limits_own_other_or_names_the_field(project):
    limit, _ = made_by(project, 'limit_shocks', **READ, statistic='envelope')
    top = float(project[limit].abscissa[-1])
    spec, _ = made_by(project, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+',
                      band_low=60.0)
    assert float(project[spec].abscissa[-1]) == pytest.approx(top)
    assert 50.0 < float(project[spec].abscissa[0]) <= 60.0
    with pytest.raises(ProtocolError, match='"Limit from" is 60 Hz and "Limit to" is 0'):
        run(project, 'limit_shocks', **READ, statistic='envelope', band_low=60.0)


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
    assert any('the full-scale range of 1Z+, 2Z+ is not stated' in row['value']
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
    assert [entry['record'] for entry in step['quality']][:2] == ['Drop A', 'Drop B']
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
    # a limit under the least a standard accepts is a finding, and not said twice
    assert all(note[0].upper() + note[1:] in notes for note in core.notes
               if 'no floor was asked for' not in note)
    # what is found of the limit is said before what is noted of the records it is over
    noted = next((each['rows'] for each in views if each.get('title') == 'Notes'), [])
    if 'under_shock_floor' in kinds(step):
        assert str(noted[0]['value']).startswith('Limit under the least a standard accepts')
    assert ('under_shock_floor' in kinds(step)) == any(
        'no floor was asked for' in note for note in core.notes)
    assert replay(project, project['Record'])['identical']


def test_a_record_left_out_by_choice_is_named(project):
    added, views = made_by(project, 'limit_shocks', **READ, statistic='envelope',
                           reject='Drop B event 1\nDrop B event 2, 2Z+')
    core = se.limit_across(core_events(project), 'envelope', reject=[
        ('Drop B event 1', '1Z+'), ('Drop B event 1', '2Z+'), ('Drop B event 2', '2Z+')])
    np.testing.assert_array_equal(project[added].ordinate[0], core.limit.levels)
    (said,) = [row['value'] for row in found(views, 'Notes')['rows']
               if 'rejected by choice' in row['value']]
    assert '3 in all' in said
    assert all(each in said for each in ('Drop B event 1 1Z+', 'Drop B event 1 2Z+',
                                         'Drop B event 2 2Z+'))
    with pytest.raises(ProtocolError, match='there is no record'):
        run(project, 'limit_shocks', **READ, reject='Drop C event 1')


def test_a_rejected_record_is_used_only_by_a_persons_acceptance_by_name():
    p = service(a=record(1.0, change=clip))
    given = {**READ, 'statistic': 'envelope', 'restore': 'Drop A event 1, 1Z+'}
    with pytest.raises(ProtocolError, match='Accept a Finding'):
        run(p, 'limit_shocks', **given)
    with pytest.raises(ProtocolError, match='only when a person accepts') as error:
        run(p, 'limit_shocks', **given, derivation='Record')
    assert not p['Record'].steps, 'a refused step leaves nothing behind'
    with pytest.raises(ProtocolError, match='person\'s alone'):
        run(p, 'accept_derivation_finding', 'helper', derivation='Record',
            finding=condition_in(error), by='helper')
    with pytest.raises(ProtocolError, match='nothing in this derivation raised the finding'):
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


def test_a_limit_over_the_points_of_each_record_says_how_many_records_it_is_and_their_k(project):
    from hertzforge.core.field_limit import tolerance_factor

    for name in ('Drop A', 'Drop B'):
        project[name].shocks = WINDOWS[:1]
    given = {**READ, 'statistic': 'tolerance', 'coverage': 0.95, 'confidence': 0.5,
             'derivation': 'Record'}
    run(project, 'limit_shocks', **given)
    (put,) = [each for entry in project['Record'].steps[-1]['quality']
              for each in entry.get('findings', ()) if each['kind'] == 'points_as_records']
    assert put['severity'] == 'note' and put['details']['sheet'] == (
        'The limit is over 4 shock spectra, which are 2 records at 2 points. The points of one '
        'record are not independent, so the limit rests on less than 4 records. It stands at k = '
        f'{tolerance_factor(4, 0.95, 0.5):.4g}, for 4. With one point of each, k for 2 would be '
        f'{tolerance_factor(2, 0.95, 0.5):.4g}.')
    run(project, 'limit_shocks', **given, dofs='1Z+')
    assert 'points_as_records' not in kinds(project['Record'].steps[-1])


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


@pytest.mark.parametrize('tolerance, upper', [('MIL-STD-810H', 6.0), ('NASA-STD-7003A', 6.0)])
def test_a_shape_far_over_its_limit_is_a_finding_as_it_is_for_random(project, tolerance, upper):
    limit, _spec = shaped(project, tolerance=tolerance)
    step = project['Record'].steps[-1]
    (finding,) = [each for each in step['quality'][0]['findings']
                  if each['kind'] == 'profile_overshoot']
    held = step['quality'][0]['overshoot_db']
    assert held['most'] > upper and held['mean'] > 3.0
    assert finding['measured'] == pytest.approx(held['most'])
    assert finding['limit'] == pytest.approx(upper)
    assert finding['severity'] == 'look' and finding['record_name'] == limit
    # the most is what the finding measured, and is not said again
    assert f'{held["most"]:.2f} dB' not in finding['effect']
    assert f'On average it is over by {held["mean"]:.2f} dB' in finding['effect']
    rows = run(project, 'open_findings', derivation='Record')[1]['rows']
    assert [row[1] for row in rows if row[2].startswith('Profile higher')] == ['Needs a look']


def test_a_shape_is_held_to_each_size_by_itself():
    from types import SimpleNamespace as Held

    from hertzforge.service.ops_specify_shock import MOST_OVER_DB, _over_limit

    f = np.array([100.0, 1000.0, 5000.0])

    def found(over, mean, limits):
        shape = Held(covered=f, points=None, overshoot_db=np.array(over),
                     mean_overshoot_db=mean)
        spec = Held(abscissa=f, ordinate=np.ones((1, 3)), limits=limits, response_dof=['1Z+'])
        return [(each.measured, round(each.limit, 6)) for each in _over_limit('L', shape, spec)]

    split = {'warning_upper': np.array([10 ** (np.array([6.0, 6.0, 9.0]) / 20)])}
    # the tolerance is read at each line: 8 dB is inside 9 at 5000 Hz, 7 dB is over 6 at 1000 Hz
    assert found([0.0, 5.9, 8.0], 2.9, split) == []
    assert found([0.0, 7.0, 8.0], 2.9, split) == [(7.0, 6.0)]
    # the abort's edge, where there is one
    assert found([0.0, 7.0, 0.0], 2.9, {
        **split, 'abort_upper': np.array([10 ** (np.full(3, 8.0) / 20)])}) == []
    # none carried: this project's own
    assert found([0.0, 5.9, 0.0], 2.9, {}) == []
    assert found([0.0, 6.1, 0.0], 2.9, {}) == [(6.1, MOST_OVER_DB)]
    # the average by itself, with the most
    assert found([5.0, 1.0, 1.0], 3.1, split) == [(5.0, 6.0)]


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
    with pytest.raises(ProtocolError, match='lowers the test under its environment') as error:
        run(project, 'margin_shock', **given)
    accept(project, condition_in(error))
    with pytest.raises(ProtocolError, match='lowers the test under its environment'):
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


def test_spectra_of_several_channels_say_that_the_timing_between_them_is_open(project):
    """A note on the step that uses such a specification, in the seed of a setup and in
    nothing that has one channel."""
    from hertzforge.io import seeds

    _limit, one = shaped(project)
    made_by(project, 'synthesize_shock_pulse', specification=one, sample_rate=RATE)
    held = project[one]
    project.add('Both', ShockSpecification(
        held.abscissa, np.repeat(held.ordinate, 2, axis=0), response_dof=['1Z+', '2Z+'],
        ordinate_dim=['acceleration'] * 2, ordinate_unit=['g'] * 2, q=held.q,
        **{name: np.repeat(limit, 2, axis=0) for name, limit in held.limits.items()}))
    _added, views = made_by(project, 'synthesize_shock_pulse', specification='Both',
                            derivation='Record', sample_rate=RATE, tolerance='MIL-STD-810H', duration=0.012)
    first, second = ([f for entry in step['quality'] for f in entry.get('findings', ())
                      if f['kind'] == 'timing_open'] for step in project['Record'].steps[-2:])
    assert first == [] and len(second) == 1
    note = SpecifyFinding.from_dict(second[0])
    assert note.severity == 'note' and note.channel_name == '1Z+, 2Z+'
    assert 'timing and the polarity between the channels unspecified' in note.effect
    assert 'one instant with one polarity' in note.effect
    assert note.title in str(found(views, 'Findings'))
    assert not any('polarity' in said for said in seeds.seed(project, one, 'srs')['notes'])
    assert any('polarity' in said for said in seeds.seed(project, 'Both', 'srs')['notes'])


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
    assert step['stage'] == 'combine' and step['note'] == 'Nothing was scaled'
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


def test_accepting_a_clipped_pulse_settles_what_the_step_found_of_it():
    """One act: the flat top it says is not asked about again at issue, also after a rename. What
    else the step found of the pulse is another matter and still waits."""
    p = service(a=record(1.0, change=clip))
    given = {'source': 'Drop A', 'derivation': 'Record'}
    with pytest.raises(ProtocolError, match='is clipped') as error:
        run(p, 'replicate_shock', **given)
    accept(p, condition_in(error))
    run(p, 'replicate_shock', **given)

    def blocking():
        return [each[1] for each in findings(p, p['Record'])]
    assert 'flat_top' in kinds(p['Record'].steps[0])
    assert not any('Flat top' in each for each in blocking())
    assert any('Velocity that does not come back' in each for each in blocking())
    p.rename('Drop A', 'First Drop')
    assert not any('Flat top' in each for each in blocking())
    p['Record']._acceptances.clear()
    assert any('Flat top' in each for each in blocking()), 'it holds only while it is accepted'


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
    accept_no_check(project)
    run(project, 'issue_derivation', with_open=True, derivation='Record', specification=spec, by='A. Reviewer')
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


def test_the_velocity_change_stated_for_a_record_is_kept_for_a_replication(project):
    from hertzforge.service import kept_values

    run(project, 'screen_shocks', source='Drop A', known_change='0.001 m/s', derivation='Record',
        per_octave='12')
    (kept,) = [row for row in kept_values.rows(project, 'Record')
               if row[:2] == ['project.replicate_shock', 'known_change']]
    assert (kept[2], kept[5]) == ('0.001 m/s', 'Drop A')


def test_each_is_offered_at_its_stage_for_a_shock_alone():
    at = {op: stage for stage, offered in env.STAGE_OPERATIONS.items() for op, kinds in offered
          if kinds == ('shock',) and op not in (                      # `ops_specify_issue`'s
              'project.issue_to_srs', 'project.issue_to_mimo_shock')}
    assert at == {
        'project.propose_shocks': 'screen',
        'project.propose_shocks_of_several': 'screen',
        'project.set_shock': 'screen', 'project.remove_shock': 'screen',
        'project.detect_shocks': 'screen',
        'project.set_number_of_shocks': 'margin_duration',
        'project.suggest_shock_settings': 'screen', 'project.screen_shocks': 'screen',
        'project.condition_shocks': 'screen', 'project.reduce_shocks': 'reduce',
        'project.limit_shocks': 'combine', 'project.shape_shock': 'shape',
        'project.margin_shock': 'margin_duration',
        'project.synthesize_shock_pulse': 'check_issue',
        'project.replicate_shock': 'combine'}
    assert set(at) - {'project.propose_shocks_of_several', 'project.set_number_of_shocks',
                      'project.set_shock', 'project.remove_shock', 'project.detect_shocks'} == {
        op.id for op in SHOCK_OPERATIONS}


# ---- what holds an issue -------------------------------------------------------------------


def waits(p, spec):
    """What still holds the issue of a specification."""
    record, life = p['Record'], p['Life']
    return {each.finding for each in open_findings(p, record, life, life.event('Release'), spec)
            if each.severity == 'blocks' and each.kind != 'no_check'}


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
    accept_no_check(p)
    run(p, 'issue_derivation', with_open=True, derivation='Record', specification=spec, by='A. Person')
    told = '\n'.join(b['text'] for b in derivation_blocks(p) if b['kind'] == 'text')
    blocking = [line for line in told.split('\n') if ', blocks issue: ' in line
                and 'No check was made' not in line]
    assert blocking and all('its record was left out by a person at the station, not named, '
                            in line for line in blocking)


def test_it_is_the_limit_a_specification_rests_on_that_leaves_a_record_out():
    p = service(b=record(0.5, seed=1))
    given = {'full_scale': 103 * G}
    _limit, used = shaped(p, **given)
    held = waits(p, used)
    assert held and all('Drop A event 1, 1Z+' in each for each in held)
    _limit, without = shaped(p, **given, reject='Drop A event 1, 1Z+')
    assert waits(p, without) == set()
    # and it stands in place of the first, which is in the history with its limit
    assert without == used and len(p['Record'].steps) == 2
    assert [each['step']['operation'] for each in p['Record'].history] == [
        'project.limit_shocks', 'project.shape_shock']
    assert not p['Record'].history[0]['step']['params'].get('reject')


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
    accept_no_check(p)
    run(p, 'issue_derivation', with_open=True, derivation='Record', specification=spec, by='A. Person')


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
    accept_no_check(project)
    run(project, 'issue_derivation', with_open=True, derivation='Record', specification=margined, by='A. Person')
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


def test_a_finding_accepted_of_one_record_waits_again_for_another_of_its_name():
    def quietless(level):
        made = record(level)
        made.shocks = (Shock(0.0, 0.5),)
        return made

    p = service(a=quietless(1.0))
    waits = 'No quiet stretch'

    def limited():
        run(p, 'limit_shocks', **READ, derivation='Record')
        return [each[1] for each in findings(p, p['Record']) if waits in each[1]]
    waiting = limited()
    assert waiting
    for each in waiting:
        accept(p, each)
    assert not [each for each in findings(p, p['Record']) if waits in each[1]]
    p['Drop A'] = quietless(3.0)
    assert [each for each in limited() if 'Drop A' in each]


# ---- proposing the shocks of a long record --------------------------------------------------

FIND_RATE = 10240.0


def flight(change=None, label=HARDWARE):
    """Twenty seconds of quiet with three shocks of different size on two channels, unmarked."""
    t = np.arange(int(20 * FIND_RATE)) / FIND_RATE
    rows = np.random.default_rng(7).normal(0.0, 0.02, (2, t.size))
    for at, peak in ((3.0, 20.0), (9.0, 200.0), (15.0, 800.0)):
        s = np.maximum(t - at, 0.0)
        w = 2 * np.pi * 300.0
        # a velocity that comes back to rest, as a sound record's does
        speed = (1 - np.exp(-w * s)) * np.exp(-60.0 * s) * np.sin(w * s)
        a = np.gradient(speed, 1 / FIND_RATE)
        rows += a * peak / np.abs(a).max()
    if change is not None:
        change(rows)
    made = TimeHistory(t, rows, response_dof=['1Z+', '2Z+'], ordinate_dim=['acceleration'] * 2,
                       ordinate_unit=['g'] * 2)
    made.source = label
    return made


def dropped(rows):
    """A dropout in the ring of the second shock, on the second channel."""
    rows[1, int(9.02 * FIND_RATE):int(9.04 * FIND_RATE)] = np.nan


FIND = {'source': 'Flight', 'derivation': 'Record'}


def test_the_proposals_are_the_mathematics_own_and_nothing_is_marked(project, validate):
    project.add('Flight', flight())
    before = list(project), content_hash(project['Flight'])
    views = run(project, 'propose_shocks', **FIND)
    wire_views(views, validate)
    want = se.propose_events(project['Flight'])
    table = found(views, 'Events proposed')['rows']
    assert [row[1:3] for row in table] == [[f'{e.start:.4f}', f'{e.stop:.4f}']
                                           for e in want.events]
    assert [row[10] for row in table] == [e.why for e in want.events]
    assert [row[-1] for row in table] == ['Proposed'] * 3
    assert len(views[0]['regions']) == 3
    assert (list(project), content_hash(project['Flight'])) == before
    assert project['Record'].steps == [] or not project['Record'].steps
    assert 'not screened by Screen Data' in str(found(views, 'Notes')['rows'])


def test_the_rule_marks_a_copy_that_the_shock_reduction_reads(project, validate):
    project.add('Flight', flight(dropped))
    added, views = made_by(project, 'propose_shocks', accept='clear', **FIND)
    wire_views(views, validate)
    want = se.propose_events(project['Flight']).events
    assert not project['Flight'].shocks and project[added].source == HARDWARE
    assert project[added].shocks == (want[0].shock, want[2].shock)
    step = project['Record'].steps[-1]
    assert (step['stage'], step['produced'][0]['name']) == ('screen', added)
    assert step['chosen']['accept']['by'] == 'person'
    assert step['chosen']['rise_db']['by'] == 'default'
    assert want[0].why in step['note'] and 'by the rule' in step['note']
    assert step['presets'][0]['name'].endswith("this project's own")
    held = [f for q in step['quality'] for f in q.get('findings', ())]
    assert [(f['kind'], f['severity']) for f in held] == [('event_not_marked', 'look')]
    assert 'touches samples that are not data' in held[0]['effect']
    # and the reduction there was before takes it from here
    reduced, _ = made_by(project, 'reduce_shocks', source=added, per_octave='12', low=50.0,
                         high=1000.0, derivation='Record')
    assert project[reduced].num_records == 4
    assert replay(project, project['Record'])['identical']


def test_a_person_may_list_the_event_the_rule_left_and_an_agent_may_not(project):
    project.add('Flight', flight(dropped))
    listed = {**FIND, 'accept': 'listed', 'events': '1, 2'}
    with pytest.raises(ProtocolError) as refusal:
        run(project, 'propose_shocks', agent='helper', **listed)
    assert refusal.value.reason == 'person_only'
    added, _ = made_by(project, 'propose_shocks', **listed)
    assert len(project[added].shocks) == 2
    held = [f for q in project['Record'].steps[-1]['quality'] for f in q.get('findings', ())]
    assert [f['kind'] for f in held] == ['event_cut', 'event_not_marked']
    # what a person listed is worked out again whoever asks for the replay
    assert acting.running_as('helper', replay, project, project['Record'])['identical']
    # in the same derivation the person's listing stands; in one of its own the rule marks
    by_agent, _ = made_by(project, 'propose_shocks', agent='helper', accept='clear', **FIND)
    step = project['Record'].steps[-1]
    assert step['params']['events'] == '1, 2' and step['chosen']['events']['by'] == 'person'
    assert project[by_agent].shocks == project[added].shocks
    run(project, 'start_derivation', event='Release', name='Other')
    alone, _ = made_by(project, 'propose_shocks', agent='helper', accept='clear',
                       source='Flight', derivation='Other')
    assert project['Other'].steps[-1]['chosen']['accept']['by'] == 'agent'
    assert len(project[alone].shocks) == 2 and project[alone].shocks != project[added].shocks


@pytest.mark.parametrize(('given', 'said'), [
    ({'accept': 'listed'}, 'list the events'), ({'accept': 'listed', 'events': '9'}, 'no event 9'),
    ({'accept': 'listed', 'events': 'x'}, 'numbers'), ({'events': '1'}, 'pick The events listed'),
    ({'dofs': '9Z+'}, 'no acceleration channel'), ({'source': 'Quiet', 'accept': 'clear'},
                                                   'No shock was found')])
def test_what_marking_refuses(project, given, said):
    project.add('Flight', flight())
    quiet = flight()
    quiet.ordinate[:] = np.random.default_rng(1).normal(0.0, 0.02, quiet.ordinate.shape)
    project.add('Quiet', quiet)
    with pytest.raises(ProtocolError, match=said):
        run(project, 'propose_shocks', **{**FIND, **given})
    assert not project['Record'].steps


def test_the_events_suggested_say_why_the_others_are_left(project):
    from hertzforge.service import ops_specify_shock as shocks
    from hertzforge.service import specify_status

    project.add('Flight', flight(dropped))
    form = {'source': 'Flight', 'accept': 'listed'}
    said = specify_status._suggest(project, 'project.suggest_shock_events', form)
    assert said == shocks.suggest_shock_events(project, form)
    assert said['value'] == '1, 3' and '2 of 3' in said['reason']
    assert 'event 2 (event touches samples that are not data)' in said['reason']
    with pytest.raises(ProtocolError, match='pick the measured record'):
        shocks.suggest_shock_events(project, {})


def test_a_screened_record_is_read_with_its_own_mask_and_channels(project):
    from hertzforge.core import screen_record

    project.add('Flight', flight(dropped))
    run(project, 'screen_data', source='Flight', derivation='Record')
    (screened,) = [n for n, o in project.items() if screen_record.screen_of(o) is not None]
    views = run(project, 'propose_shocks', source=screened, derivation='Record')
    table = found(views, 'Events proposed')['rows']
    assert len(table) == 3 and 'missing samples' in table[1][11]
    assert not any('not screened' in str(view) for view in views)
    added, _ = made_by(project, 'propose_shocks', source=screened, accept='clear',
                       derivation='Record')
    assert screen_record.screen_of(project[added]) is not None


def test_a_clipped_shock_is_proposed_with_that_said(project):
    def clipped(rows):
        np.clip(rows, -300.0, 300.0, out=rows)
    project.add('Flight', flight(clipped))
    table = found(run(project, 'propose_shocks', full_scale=300.0, **FIND),
                  'Events proposed')['rows']
    assert [('clipped samples' in row[11]) for row in table] == [False, False, True]


def repeating(every=0.3, seconds=10.0, offset=(0.0, 0.0), begins=0.0, rows=None):
    """Noise of 1 m/s^2 rms with 40 dB rings `every` so many seconds, on two channels."""
    t = np.arange(int(seconds * FIND_RATE)) / FIND_RATE
    noise = np.random.default_rng(3).normal(0.0, 1.0, (2, t.size))
    for at in np.arange(0.15, seconds - 0.04, every):
        s = np.maximum(t - at, 0.0)
        noise += (t >= at) * 100.0 * np.exp(-20 * np.pi * s) * np.sin(400 * np.pi * s)
    made = TimeHistory(begins + t, noise + np.array(offset)[:, None],
                       response_dof=['1Z+', '2Z+'], ordinate_dim=['acceleration'] * 2)
    made.source = HARDWARE
    return made


def test_every_one_of_33_repeated_shocks_is_marked_and_the_step_says_how(project, validate):
    project.add('Flight', repeating())
    added, views = made_by(project, 'propose_shocks', accept='clear', **FIND)
    wire_views(views, validate)
    assert len(project[added].shocks) == 33
    step = project['Record'].steps[-1]
    assert 'threshold 12 dB over it' in step['note'] and 'of the record is over' in step['note']
    held = next(q for q in step['quality'] if 'backgrounds' in q)
    assert held['backgrounds']['1Z+']['rms'] == pytest.approx(1.0, rel=0.05)
    assert any('is not proposed' in note for note in held['notes'])
    assert step['chosen']['rise_db']['by'] == step['chosen']['floor']['by'] == 'default'


def test_a_stated_threshold_and_background_are_used_and_are_the_persons(project):
    project.add('Flight', repeating(1.0))
    given = {**FIND, 'accept': 'clear', 'floor': 2.0, 'threshold': 20.0}
    made_by(project, 'propose_shocks', **given)
    step = project['Record'].steps[-1]
    assert step['chosen']['floor']['by'] == step['chosen']['threshold']['by'] == 'person'
    held = next(q for q in step['quality'] if 'backgrounds' in q)['backgrounds']['1Z+']
    assert (held['rms'], held['threshold']) == (pytest.approx(2.0), pytest.approx(20.0))
    assert held['floor_stated'] and held['threshold_stated'] and 'as stated' in step['note']
    assert replay(project, project['Record'])['identical']
    with pytest.raises(ProtocolError, match='stated twice'):
        run(project, 'propose_shocks', **{**given, 'rise_db': 12.0})


def test_a_background_not_to_be_relied_on_is_a_finding_and_in_the_refusal(project):
    project.add('Flight', repeating(0.06))
    views = run(project, 'propose_shocks', **FIND)
    assert 'State a background or a threshold' in str(found(views, 'Said against the background'))
    with pytest.raises(ProtocolError, match='State a background or a threshold'):
        run(project, 'propose_shocks', accept='clear', **FIND)
    louder = repeating(5.0, 20.0)
    louder.ordinate[:, int(6 * FIND_RATE):] *= 10.0
    project.add('Louder', louder)
    made_by(project, 'propose_shocks', source='Louder', accept='clear', derivation='Record')
    held = [f['kind'] for q in project['Record'].steps[-1]['quality']
            for f in q.get('findings', ())]
    assert 'background_unsteady' in held


def test_the_table_gives_a_peak_with_its_channels_offset_out(project):
    record = repeating(5.0, 20.0, offset=(0.0, 300.0))
    # the shocks are on the first channel alone
    record.ordinate[1] = 300.0 + np.random.default_rng(8).normal(0.0, 1.0, record.ordinate[1].size)
    project.add('Flight', record)
    views = run(project, 'propose_shocks', **FIND)
    table = found(views, 'Events proposed')
    peak, offset, channel = (next(k for k, name in enumerate(table['columns'])
                                  if str(name).startswith(start))
                             for start in ('Peak [', 'Offset taken out', 'Channel'))
    for row in table['rows']:
        assert float(row[peak]) == pytest.approx(92.5, abs=4.0)
        assert float(row[offset]) == pytest.approx(0.0, abs=0.2) and row[channel] == '1Z+'


def test_the_step_records_the_window_that_was_used(project):
    project.add('Flight', repeating(5.0, 20.0))
    made_by(project, 'propose_shocks', accept='clear', **{**FIND, 'window': 0.00052})
    step = project['Record'].steps[-1]
    held = next(q for q in step['quality'] if 'window_used' in q)
    assert step['params']['window'] == 0.00052
    assert held['window_used'] == pytest.approx(4 * round(0.00013 * FIND_RATE) / FIND_RATE)
    assert 'and not the 0.52 ms asked for' in step['note']


def test_times_say_what_they_are_from_and_match_the_plot(project):
    project.add('Flight', repeating(5.0, 20.0, begins=100.0))
    given = {**FIND, 'lead': 0.0}
    _added, views = made_by(project, 'propose_shocks', accept='clear', **given)
    table = found(views, 'Events proposed')
    assert table['columns'][1:4] == ["Start [s from the record's start]",
                                     "End [s from the record's start]",
                                     'Starts on the plot at [s]']
    for row, region in zip(table['rows'], views[0]['regions'], strict=True):
        assert float(row[3]) - float(row[1]) == pytest.approx(100.0)
        assert region['x0'] == pytest.approx(float(row[3]), abs=1e-3)
    assert "s from the record's start" in project['Record'].steps[-1]['note']
    project.add('From zero', repeating(5.0, 20.0))
    at_zero = found(run(project, 'propose_shocks', source='From zero', **{
        key: value for key, value in FIND.items() if key != 'source'}), 'Events proposed')
    assert 'Starts on the plot at [s]' not in at_zero['columns']


def test_the_windows_already_marked_are_kept_and_said(project):
    record = repeating(5.0, 20.0)                   # shocks at 0.15, 5.15, 10.15 and 15.15 s
    record.shocks = (Shock(18.0, 0.2), Shock(5.1, 0.3))
    project.add('Flight', record)
    added, views = made_by(project, 'propose_shocks', accept='clear', **FIND)
    kept, second, *new = project[added].shocks
    assert (kept, second) == record.shocks
    assert [each.start for each in new] == pytest.approx([0.13, 10.13, 15.13], abs=0.002)
    step = project['Record'].steps[-1]
    assert '3 of 4 events proposed are marked' in step['note']
    assert '2 windows were already marked on Flight and are kept' in step['note']
    assert 'Event 2 at 5.15' in step['note']
    assert ', in Flight: ' in step['note'] and 'Event 1 at 0.' in step['note']
    assert 's is in window 2 already marked on Flight' in step['note']
    notes = next(q for q in step['quality'] if 'backgrounds' in q)['notes']
    assert any('already marked' in note for note in notes)
    # one marked before is not one left out
    assert not [f for q in step['quality'] for f in q.get('findings', ())]
    assert [row[-1] for row in found(views, 'Events proposed')['rows']] == [
        'Marked', 'Marked before', 'Marked', 'Marked']
    assert len(project['Flight'].shocks) == 2
    assert replay(project, project['Record'])['identical']
    with pytest.raises(ProtocolError, match='nothing to mark'):
        run(project, 'propose_shocks', source=added, accept='clear', derivation='Record')


def test_an_agents_run_keeps_what_a_person_stated_and_listed(project):
    project.add('Flight', repeating(5.0, 20.0))
    first, _ = made_by(project, 'propose_shocks', accept='listed', events='1', rise_db=15.0,
                       **FIND)
    # an agent that asks for its own threshold and for every event
    again, _ = made_by(project, 'propose_shocks', agent='helper', accept='clear', rise_db=12.0,
                       lead=0.001, **FIND)
    step = project['Record'].steps[-1]
    assert step['params']['rise_db'] == 15.0 and step['chosen']['rise_db']['by'] == 'person'
    assert step['chosen']['accept']['by'] == step['chosen']['events']['by'] == 'person'
    # the numbers are of the events the person's sizes found, so all the sizes are theirs
    assert step['params']['lead'] == pytest.approx(0.02)
    assert project[again].shocks == project[first].shocks and len(project[again].shocks) == 1
    assert 'as a person stated it in step 1' in step['note']
    assert 'agent helper asked for 12.0' in step['note']
    with pytest.raises(ProtocolError) as refusal:
        run(project, 'propose_shocks', agent='helper', accept='clear', afresh=True, **FIND)
    assert refusal.value.reason == 'person_only'
    assert replay(project, project['Record'])['identical']
    # a person's own run is by what they send, and keeps the threshold they do not send
    made_by(project, 'propose_shocks', accept='clear', **FIND)
    step = project['Record'].steps[-1]
    assert step['params']['rise_db'] == 15.0 and step['params']['accept'] == 'clear'
    made_by(project, 'propose_shocks', accept='clear', afresh=True, **FIND)
    assert project['Record'].steps[-1]['params']['rise_db'] == 0.0


def test_a_listing_is_not_kept_for_a_record_that_changed(project):
    project.add('Flight', repeating(5.0, 20.0))
    made_by(project, 'propose_shocks', accept='listed', events='1', **FIND)
    project['Flight'] = repeating(4.0, 20.0)
    with pytest.raises(ProtocolError, match='a person lists them again') as refusal:
        run(project, 'propose_shocks', agent='helper', accept='clear', **FIND)
    assert refusal.value.reason == 'person_only'


def test_a_replay_uses_the_background_and_threshold_the_step_resolved(project, monkeypatch):
    from hertzforge.core import shock_environment as se

    project.add('Flight', repeating(2.0, 30.0))
    made_by(project, 'propose_shocks', accept='clear', **FIND)
    held = next(q for q in project['Record'].steps[-1]['quality'] if 'backgrounds' in q)
    assert held['estimator'] == se.CLOSEST_QUARTER
    assert {'rms', 'scatter_db', 'rise_db', 'release_db', 'largest',
            'threshold'} <= set(held['backgrounds']['2Z+'])
    # whatever a later version reads a background as
    monkeypatch.setattr(se, '_background', lambda level: (30.0, 5.0))
    monkeypatch.setattr(se, '_largest_between', lambda *_: 0.5)
    assert replay(project, project['Record'])['identical']


def test_a_step_from_before_the_estimator_was_named_gives_what_it_gave(project):
    """The step the quietest-tenth reading recorded of this record: 2 of its 15 shocks, each
    started early, in place of the window already marked."""
    from hertzforge.core.environment import content_hash

    record = repeating(2.0, 30.0)
    record.shocks = (Shock(18.0, 0.2),)
    project.add('Flight', record)
    added, _ = made_by(project, 'propose_shocks', accept='clear', **FIND)
    project[added].shocks = (Shock(2.1204296875, 0.14109374999999974),
                             Shock(12.121796875000001, 0.13855468749999894))
    step = project['Record'].steps[-1]
    step['produced'][0]['sha256'] = content_hash(project[added])
    for name in ('threshold', 'floor', 'afresh'):
        step['params'].pop(name)
        step['chosen'].pop(name)
    step['params']['rise_db'] = 12.0
    held = next(q for q in step['quality'] if 'backgrounds' in q)
    del held['estimator'], held['window_used']
    held['backgrounds'] = {
        '1Z+': {'rms': 0.9897551762609637, 'scatter_db': 3.4691579476646623,
                'rise_db': 13.87663179065865, 'release_db': 6.938315895329325,
                'largest': 90.87514180077375, 'start': 1.1400390625, 'stop': 4.1412109375},
        '2Z+': {'rms': 0.9947019201775052, 'scatter_db': 3.4510002796119257,
                'rise_db': 13.804001118447703, 'release_db': 6.902000559223851,
                'largest': 91.2933768941821, 'start': 10.95859375, 'stop': 13.959765625}}
    assert replay(project, project['Record'])['identical']


@pytest.fixture
def flights(project):
    """Two records with shocks, one with none said nothing against, and one too short."""
    project.add('Flight', flight())
    project.add('Flight (2)', flight())
    whole = project['Flight']
    for name, stop in (('Short', 200), ('Quiet', None)):
        y = np.real(np.asarray(whole.ordinate)).copy()
        if name == 'Quiet':
            y = 1e-3 * np.random.default_rng(3).standard_normal(y.shape)
        cut = type(whole)(whole.abscissa[:stop], y[:, :stop], **whole.record_fields())
        project.add(name, cut)
    return project


SEVERAL = 'Flight\nFlight (2)\nShort\nQuiet'


def marks_of(project, step):
    return {entry['name']: len(project[entry['name']].shocks) for entry in step['produced']}


def test_several_records_are_one_step_that_replays_each_by_its_own_background(flights):
    project = flights
    project['Flight (2)'].ordinate = 2.0 * np.asarray(project['Flight (2)'].ordinate)
    views = run(project, 'propose_shocks_of_several', records=SEVERAL, derivation='Record')
    steps = project['Record'].steps
    assert [step['operation'] for step in steps] == ['project.propose_shocks_of_several']
    step = steps[0]
    assert len(step['produced']) == 2 and all(marks_of(project, step).values())
    assert [entry['name'] for entry in step['reads']] == SEVERAL.split('\n')
    held = {entry['record']: entry['backgrounds'] for entry in step['quality']
            if 'backgrounds' in entry}
    dof = next(iter(held['Flight']))
    assert held['Flight (2)'][dof]['rms'] == pytest.approx(2.0 * held['Flight'][dof]['rms'])
    rows = {row[0]: row for row in views[0]['rows']}
    assert rows['Flight'][1] and not rows['Flight'][4]
    assert not rows['Short'][1] and 'Mark Shock' in rows['Short'][4]
    assert not rows['Quiet'][1] and rows['Quiet'][4].startswith('no event is marked')
    assert 'Short: not marked' in step['note'] and 'Quiet: not marked' in step['note']
    assert replay(project, project['Record'])['identical']


def test_the_windows_of_several_are_those_of_each_alone(flights):
    project = flights
    one, _ = made_by(project, 'propose_shocks', source='Flight', accept='clear')
    run(project, 'propose_shocks_of_several', records='Flight\nFlight (2)', derivation='Record')
    alone = [(w.start, w.stop) for w in project[one].shocks]
    for entry in project['Record'].steps[-1]['produced']:
        assert [(w.start, w.stop) for w in project[entry['name']].shocks] == alone


def test_an_agent_marking_several_leaves_what_a_person_listed(flights):
    project = flights
    run(project, 'propose_shocks', source='Flight', accept='listed', events='1',
        derivation='Record')
    views = run(project, 'propose_shocks_of_several', agent='helper',
                records='Flight\nFlight (2)', derivation='Record')
    rows = {row[0]: row for row in views[0]['rows']}
    assert not rows['Flight'][1] and 'person listed its events in step 1' in rows['Flight'][4]
    step = project['Record'].steps[-1]
    assert [entry['name'] for entry in step['reads']] == ['Flight (2)']
    assert step['params']['records'] == 'Flight (2)'


def test_what_a_person_stated_for_one_record_holds_when_an_agent_does_several(flights):
    project = flights
    run(project, 'propose_shocks', source='Flight', accept='clear', rise_db=15.0,
        derivation='Record')
    run(project, 'propose_shocks_of_several', agent='helper', records='Flight\nFlight (2)',
        derivation='Record')
    step = project['Record'].steps[-1]
    assert step['params']['rise_db'] == 15.0 and step['chosen']['rise_db']['by'] == 'person'


def test_a_short_record_is_told_what_would_read_it(flights):
    project = flights
    with pytest.raises(ProtocolError, match='or less under "Running rms over"') as refusal:
        run(project, 'propose_shocks', source='Short')
    most = float(re.search(r'Put ([\d.]+) ms', str(refusal.value))[1]) / 1000.0
    views = run(project, 'propose_shocks', source='Short', window=most)
    assert found(views, 'Shocks proposed')


def test_several_records_renamed_since_still_replay_and_are_done_again_in_place(flights):
    project = flights
    project['Flight (2)'].ordinate = 2.0 * np.asarray(project['Flight (2)'].ordinate)
    given = {'records': 'Flight\nFlight (2)', 'derivation': 'Record'}
    run(project, 'propose_shocks_of_several', **given)
    project.rename('Flight (2)', 'Louder')
    assert replay(project, project['Record'])['identical']
    many = len(project)
    run(project, 'propose_shocks_of_several', records='Flight\nLouder', derivation='Record',
        lead=0.03)
    assert len(project) == many and len(project['Record'].steps) == 1


def test_a_fault_of_many_events_is_one_row_with_how_many():
    """Six events on two channels, none with a quiet stretch ahead: one finding and one note."""
    names = [f'Drop {k}' for k in range(1, 7)]
    held = {}
    for name in names:
        held[name] = record(1.0)
        held[name].shocks = (Shock(0.0, 0.5),)
    p = service()
    for name, each in held.items():
        p.add(name, each)
    views = run(p, 'screen_shocks', **{**READ, 'source': names[0], 'more': '\n'.join(names[1:])},
                derivation='Record')
    listed = [row for row in found(views, 'Findings')['rows'] if row[2] == KINDS[
        'no_noise_reference'][0]]
    assert len(listed) == 1 and listed[0][-1] == '12'
    assert all(f'{name} event 1' in listed[0][0] for name in names) and listed[0][1] == '1Z+; 2Z+'
    notes = [row['value'] for row in found(views, 'Notes')['rows'] if 'quiet' in row['value']]
    assert len(notes) == 1 and '12 in all' in notes[0] and '8 more' in notes[0]
    # the record keeps each
    assert sum(f['kind'] == 'no_noise_reference' for entry in p['Record'].steps[0]['quality']
               for f in entry['findings']) == 12


def test_records_rejected_alike_are_one_row_with_how_many():
    names = [f'Drop {k}' for k in range(1, 6)]
    p = service()
    for name in names:
        p.add(name, record(1.0, change=clip))
    views = run(p, 'screen_shocks', **{**READ, 'source': names[0], 'more': '\n'.join(names[1:])},
                derivation='Record')
    said = found(views, 'Validity')['rows']
    assert [row['label'] for row in said] == ['Rejected', '5 records']
    assert 'Drop 1 event 1, 1Z+' in said[1]['value'] and 'and 2 more' in said[1]['value']


def test_a_record_read_with_others_and_gone_since_is_still_a_source(flights):
    project = flights
    run(project, 'propose_shocks_of_several', records='Flight\nFlight (2)', derivation='Record')
    marked = [entry['name'] for entry in project['Record'].steps[-1]['produced']]
    limit, _ = made_by(project, 'limit_shocks', source=marked[0], more=marked[1], per_octave='12',
                       statistic='envelope', derivation='Record')
    assert limit
    project.remove('Flight (2)')
    said = [each.finding for each in open_findings(project, project['Record'], project['Life'],
                                                   project['Life'].event('Release'))]
    assert any('Flight (2)' in each and 'source' in each for each in said), said


def reduced(project, source):
    made, _ = made_by(project, 'reduce_shocks', source=source, per_octave='12', low=50.0,
                      high=1000.0, derivation='Record')
    return made


def stale_steps(project):
    return {k for each in open_findings(project, project['Record'], project['Life'],
                                        project['Life'].event('Release'))
            if each.kind in ('step_stale', 'screened_since') for k in each.steps or (each.step,)}


def test_marking_one_record_alone_replaces_its_marks_from_the_step_of_several(flights):
    project = flights
    run(project, 'propose_shocks_of_several', records='Flight\nFlight (2)', derivation='Record')
    first, second = [entry['name'] for entry in project['Record'].steps[0]['produced']]
    untouched = content_hash(project[second])
    of_first, of_second = reduced(project, first), reduced(project, second)
    assert of_first and of_second and not stale_steps(project)
    names = set(project)
    views = run(project, 'propose_shocks', source='Flight', accept='listed', events='1',
                derivation='Record')
    assert set(project) == names, 'no second set of marks'
    assert len(project[first].shocks) == 1 and content_hash(project[second]) == untouched
    step = project['Record'].steps[-1]
    assert [each['name'] for each in step['produced']] == [first]
    assert 'Replaces the marks of step 1 on Flight' in step['note']
    assert 'Replaces the marks of step 1 on Flight' in str(found(views, 'Notes')['rows'])
    # what was made of the marks replaced, and nothing of the other record's
    assert stale_steps(project) == {1}
    assert replay(project, project['Record'])['identical']
    run(project, 'bring_up_to_date', derivation='Record')
    assert not stale_steps(project) and len(project[first].shocks) == 1
    assert content_hash(project[second]) == untouched


def test_marking_several_replaces_the_marks_each_had_alone(flights):
    project = flights
    first, _ = made_by(project, 'propose_shocks', source='Flight', accept='listed', events='1',
                       derivation='Record')
    reduced(project, first)
    before = set(project)
    run(project, 'propose_shocks_of_several', records='Flight\nFlight (2)', derivation='Record')
    step = project['Record'].steps[-1]
    assert [each['name'] for each in step['produced']] == [first, 'Flight (2) with shocks']
    assert set(project) - before == {'Flight (2) with shocks'}, 'no second set of marks'
    assert len(project[first].shocks) > 1
    assert 'Replaces the marks of step 1 on Flight' in step['note']
    assert 'on Flight (2)' not in step['note']
    assert stale_steps(project) == {1}
    # the events the first left out are not open any more
    said = [each.finding for each in open_findings(project, project['Record'])
            if each.kind == 'event_not_marked']
    assert not said
    assert replay(project, project['Record'])['identical']
    run(project, 'bring_up_to_date', derivation='Record')
    assert not stale_steps(project) and len(project[first].shocks) > 1


def test_the_last_marking_stands_however_often_they_take_turns(flights):
    project = flights
    both = {'records': 'Flight\nFlight (2)', 'derivation': 'Record'}
    alone = {'source': 'Flight', 'accept': 'listed', 'events': '1', 'derivation': 'Record'}
    run(project, 'propose_shocks_of_several', **both)
    names = set(project)
    run(project, 'propose_shocks', **alone)
    run(project, 'propose_shocks_of_several', **both)
    assert set(project) == names and len(project['Flight with shocks'].shocks) > 1
    run(project, 'propose_shocks', **alone)
    assert set(project) == names and len(project['Flight with shocks'].shocks) == 1
    assert 'Replaces the marks of step 3 on Flight' in project['Record'].steps[-1]['note']
    assert replay(project, project['Record'])['identical']


def test_undoing_it_gives_the_marks_it_replaced_back(flights):
    project = flights
    run(project, 'propose_shocks_of_several', records='Flight\nFlight (2)', derivation='Record')
    marked = content_hash(project['Flight with shocks'])
    run(project, 'propose_shocks', source='Flight', accept='listed', events='1',
        derivation='Record')
    assert content_hash(project['Flight with shocks']) != marked
    run(project, 'undo_last_step', derivation='Record', by='A. Person')
    assert content_hash(project['Flight with shocks']) == marked
    assert len(project['Record'].steps) == 1


def test_bringing_the_step_of_several_up_to_date_leaves_the_marks_made_since(flights):
    project = flights
    run(project, 'propose_shocks_of_several', records='Flight\nFlight (2)', derivation='Record')
    run(project, 'propose_shocks', source='Flight', accept='listed', events='1',
        derivation='Record')
    alone = content_hash(project['Flight with shocks'])
    changed = project['Flight (2)']
    changed.ordinate = 2.0 * np.asarray(changed.ordinate)
    run(project, 'bring_up_to_date', derivation='Record')
    assert content_hash(project['Flight with shocks']) == alone
    steps = project['Record'].steps
    assert [entry['name'] for entry in steps[0]['reads']] == ['Flight (2)']
    assert replay(project, project['Record'])['identical']


# ---- a marked record, opened -------------------------------------------------------------------


@pytest.mark.parametrize('op', ['propose_shocks', 'propose_shocks_of_several'])
def test_a_marked_record_opened_shows_the_events_marked_on_it(op):
    p = service()
    p['Drop A'].shocks = ()
    given = ({'source': 'Drop A', 'accept': 'clear'} if op == 'propose_shocks' else
             {'records': 'Drop A'})
    marked, views = made_by(p, op, **given, derivation='Record')
    windows = p[marked].shocks
    assert windows

    def drawn(name, **prefs):
        out = projects.show(projects.OpenProject(p), {'objects': [name], 'prefs': prefs})
        (plot,) = [each for each in out['views'] if each['view'] in ('spectrum', 'waterfall')]
        return [(each['label'], each['x0'], each['x1']) for each in plot.get('regions') or ()
                if each['kind'] == 'segment']

    begins = float(p[marked].abscissa[0])
    assert drawn(marked) == [(f'Event {k}, marked', begins + each.start, begins + each.stop)
                             for k, each in enumerate(windows, 1)]
    if op == 'propose_shocks':
        said = [each for each in views[0]['regions'] if 'marked' in each['label']]
        assert [(each['x0'], each['x1']) for each in said] == [
            each[1:] for each in drawn(marked)]
    assert drawn('Drop A') == []
    # a form that draws its own frames there keeps the plot
    assert drawn(marked, truncation={'start': 0.1, 'stop': 1.0}) == []


def test_one_shock_of_one_channel_makes_a_limit_with_the_form_as_it_opens(project):
    project['Drop A'].shocks = WINDOWS[:1]
    run(project, 'limit_shocks', source='Drop A', dofs='1Z+', per_octave='12', derivation='Record')
    step = project['Record'].steps[-1]
    assert step['params']['statistic'] == 'envelope'
    assert step['chosen']['statistic'] == {'by': 'default'}
    assert 'One record has no scatter' in step['note']
    assert 'Drop B of the event is left out' in step['note']
    # a statistic a person picks is theirs, and what it needs is asked for
    with pytest.raises(ProtocolError, match='no scatter to estimate'):
        run(project, 'limit_shocks', source='Drop A', dofs='1Z+', per_octave='12',
            statistic='tolerance', derivation='Record')


def test_findings_of_one_kind_are_counted_with_their_channels_on_the_first():
    p = service(record(1.0, change=shift), record(1.3, seed=1, change=shift))
    run(p, 'screen_shocks', source='Drop A', more='Drop B', derivation='Record',
        per_octave='12')
    listed = run(p, 'open_findings', derivation='Record')[1]
    rows = [dict(zip(listed['columns'], row, strict=True)) for row in listed['rows']]
    several = [row for row in rows if row['Of this kind']]
    kinds = [row['Shown'].split(' (')[0] for row in rows]
    assert [row['Shown'].split(' (')[0] for row in several] == [
        kind for kind in dict.fromkeys(kinds) if kinds.count(kind) > 1]
    first = several[0]
    count = kinds.count(first['Shown'].split(' (')[0])
    assert first['Of this kind'].startswith(f'{count} at ') and 'Z+' in first['Of this kind']
