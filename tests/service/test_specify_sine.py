"""A swept sine specification end to end in the service: tables and tracked levels to a limit, a
profile, a margin, notches, a sweep, an issue and the Sine setup."""

import json
import re

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core.data import Frf, TimeHistory
from hertzforge.core.progress import Cancelled
from hertzforge.core.screen_record import screen_of, with_screen
from hertzforge.core.sine import SineLevel, SineSweepSpecification
from hertzforge.core.sine_environment import UNSTATED
from hertzforge.core.specify_findings import SpecifyFinding, ways_out
from hertzforge.io import seeds
from hertzforge.project import Project
from hertzforge.report import derivation as told
from hertzforge.report.derivation import derivation_blocks
from hertzforge.report.shown import in_units
from hertzforge.service import (
    acting,
    kept_values,
    op_progress,
    ops_environment,
    ops_specify_flow,
    ops_specify_screen,
    ops_specify_sine,
    ops_specify_sine_track,
    projects,
)
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.step_facts import facts_of
from hertzforge.units import SYSTEMS

OPS = {op.id.removeprefix('project.'): op
       for op in (*ops_environment.OPERATIONS, *ops_specify_sine.OPERATIONS,
                  *ops_specify_sine_track.OPERATIONS, *ops_specify_flow.OPERATIONS,
                  *ops_specify_screen.OPERATIONS)}
G = 9.80665
INCH = 0.0254


def run(p, verb, agent=None, **given):
    op = OPS[verb]
    held = op.resolve(given, objects={name: projects.kind_of(obj) for name, obj in p.items()},
                      verbs={name: projects.verbs_of(p, name) for name in p})
    return acting.running_as(agent, op.run, p, held)


def made_by(p, verb, **given):
    before = set(p)
    views = run(p, verb, **given)
    (added,) = set(p) - before
    return added, views


def level(f, a, comment='', dof='1Z+', dim='acceleration'):
    return SineLevel(np.asarray(f, float), [np.asarray(a, float)], response_dof=[dof],
                     ordinate_dim=[dim], comment=[comment])


def document(scale=1.0):
    """0.2 in peak to peak to 14 Hz, 2 g over it to 500 Hz, as a table of three points."""
    cross = np.sqrt(2 * G / (0.1 * INCH)) / (2 * np.pi)
    return level([5.0, cross, 500.0],
                 [scale * 0.1 * INCH * (10 * np.pi) ** 2, 2 * G * scale, 2 * G * scale])


def transfer(q=10.0, fn=100.0):
    f = np.arange(2.0, 600.0, 0.25)
    r = f / fn
    h = (1 + 1j * r / q) / (1 - r ** 2 + 1j * r / q)
    return Frf(f, [h, 2 * h], response_dof=['7Z+', '8Z+'], reference_dof=['1Z+', '1Z+'],
               ordinate_dim=['acceleration/acceleration'] * 2)


def service():
    p = Project('Sine')
    p.add('Report', document())
    p.add('Model', document(0.5))
    p.add('Transfer', transfer())
    run(p, 'new_environment', name='Life')
    run(p, 'add_environment_event', event='Rotor', kind='sine', duration_s=60.0)
    for name in ('Report', 'Model'):
        run(p, 'add_environment_source', event='Rotor', source=name, source_class='table')
    run(p, 'start_derivation', event='Rotor', name='Record')
    return p


def to_profile(p, **given):
    limit, _ = made_by(p, 'limit_sines', source='Report', more='Model', statistic='envelope',
                       derivation='Record')
    return made_by(p, 'shape_sine', limit=limit, derivation='Record', **given)


def last(p):
    return p['Record'].steps[-1]


def found(p):
    return [each['kind'] for entry in last(p)['quality'] for each in entry.get('findings', ())]


def rows(views, title):
    view = next(each for each in views if each.get('title') == title)
    return {row['label']: row for row in view['rows']}


# ---- the whole route -------------------------------------------------------------------------


def test_two_tables_become_an_issued_sine_and_a_seeded_setup():
    p = service()
    profile, views = to_profile(p)
    crossed = rows(views, 'Sine profile')['Crossover, displacement to acceleration']
    assert crossed['value'] == pytest.approx(13.99, abs=0.01) and crossed['unit'] == 'Hz'
    raised, _ = made_by(p, 'margin_sine', source=profile, margin_db=3.0, why='Qualification',
                        derivation='Record')
    notched, _ = made_by(p, 'notch_sine', source=raised, how='response', function='Transfer',
                         channel='7Z+', response_limit=10.0 * G, why='Bracket limit load',
                         derivation='Record')
    spec, views = made_by(p, 'sweep_sine', source=notched, rate='2 oct/min', direction='both',
                          sweeps=4, alarm_db=1.5, abort_db=3.0, frequency_percent=2.0,
                          article_q=10.0, derivation='Record')
    assert isinstance(p[spec], SineSweepSpecification)
    entry = last(p)['quality'][0]
    # 5 to 500 Hz at 2 octaves a minute: 60 log2(100) / 2 = 199.3 s a sweep
    assert entry['sweep'] == {'rate': 2.0, 'unit': 'oct/min', 'law': 'log', 'direction': 'both',
                              'sweeps': 4, 'seconds_each': pytest.approx(199.316, abs=1e-3)}
    assert entry['test_seconds'] == pytest.approx(797.26, abs=0.01)
    assert entry['sine_tolerance_db'] == {'alarm': 1.5, 'abort': 3.0}
    # 2 g and 3 dB is 2.825 g; abs(H) is 10.05 at 100 Hz and 10 g is allowed: 9.06 dB
    (notch,) = entry['notches']
    assert notch['deepest_db'] == pytest.approx(9.06, abs=0.02)
    assert (notch['channel'], notch['control'], notch['function']) == ('7Z+', '1Z+', 'Transfer')
    assert (notch['reason'], notch['by']) == ('Bracket limit load', 'A person')
    assert found(p) == ['sweep_reach']
    json.dumps(entry)

    accept_no_check(p)
    run(p, 'issue_derivation', derivation='Record', specification=spec, by='A. Person',
        with_open=True)
    # the report says each peak and each level of the notch in the units of its page
    told = '\n'.join(in_units(block['text'], SYSTEMS['m-kg-N-s (g)'])
                     for block in derivation_blocks(p) if block['kind'] == 'text')
    assert 'acceleration 2.825 g peak)' in told
    assert 'displacement 0.007176 m peak to peak,' in told
    assert '| response | 10 | 5 to 500 |' in told
    part = seeds.seed(p, spec, 'sine')
    sets = {each['path']: each['value'] for each in part['sets']}
    assert sets['title'] == f'{spec}, revision A'
    assert sets['test.rate'] == {'law': 'log', 'oct_per_min': 2.0}
    assert sets['test.band_hz'] == [5.0, 500.0] and sets['test.direction'] == 'up'
    # two levels on the way up, a sweep each, and the four at full level
    assert sets['schedule.levels_db'] == [-12, -6, 0]
    assert sets['schedule.holds'] == [{'sweeps': 1}, {'sweeps': 1}, {'sweeps': 4}]
    assert sets['test.path'] == 'up_down' and 'test.end' not in sets
    assert sets['profile.alarm_db'] == pytest.approx([1.5, 1.5])
    at = {row['freq_hz']: row['value'] for row in sets['profile.rows']}
    assert min(at.values()) >= 0.25 and at[500.0] == pytest.approx(2.825, abs=1e-3)
    # the one thing stated that the Sine module has no setting for
    (left,) = part['not_filled']
    assert (left['label'], left['lines']) == ('Tolerance on frequency', ['±2 %'])
    assert 'a tick of 857 ms or less holds this' in left['why']


def test_the_sheet_of_a_notched_sweep_keeps_its_plot():
    """Its 29 points with four limits each left no room for it; the limits are the tolerance, which
    the page says."""
    p = service()
    raised, _ = made_by(p, 'margin_sine', source=to_profile(p)[0], margin_db=3.0,
                        why='Qualification', derivation='Record')
    notched, _ = made_by(p, 'notch_sine', source=raised, how='response', function='Transfer',
                         channel='7Z+', response_limit=10.0 * G, why='Bracket limit load',
                         derivation='Record')
    spec, _ = made_by(p, 'sweep_sine', source=notched, rate='2 oct/min', direction='both',
                      sweeps=4, alarm_db=1.5, abort_db=3.0, derivation='Record')
    accept_no_check(p)
    run(p, 'issue_derivation', derivation='Record', specification=spec, by='A. Person',
        with_open=True)
    page = told.sheet(p['Record'], p['Life'], p)
    laid = told._laid_out(page)
    assert len(laid['plots']) == 1 and not laid['tables_left']
    assert page['table']['columns'] == ['Channel', 'Frequency (Hz)', 'Level', 'Unit']
    assert 'the tolerance above' in page['table']['why']
    assert dict(page['facts'])['Tolerance'] == 'alarm ±1.5 dB, abort ±3 dB, chosen by a person'
    assert dict(page['facts'])['Sweep'].endswith('; tolerance on frequency not stated')


def test_what_a_laboratory_needs_and_nobody_stated_is_a_finding_and_the_draft_keeps_it():
    p = service()
    profile, _ = to_profile(p)
    spec, _ = made_by(p, 'sweep_sine', source=profile, rate='1 Hz/s', derivation='Record')
    assert found(p) == ['sweeps_not_stated', 'sine_tolerance_not_stated', 'sweep_reach']
    assert 'No alarm and no abort and no frequency tolerance is stated' in str(last(p)['quality'])
    assert 'test_seconds' not in last(p)['quality'][0]
    part = seeds.seed(p, spec, 'sine')
    assert 'schedule.holds' not in [each['path'] for each in part['sets']]
    assert 'Sweeps at full level' in [each['label'] for each in part['not_filled']]


def test_a_sweep_one_way_runs_every_sweep_that_way():
    p = service()
    profile, _ = to_profile(p)
    spec, _ = made_by(p, 'sweep_sine', source=profile, rate='1 oct/min', direction='down',
                      sweeps=3, alarm_db=1.0, abort_db=2.0, derivation='Record')
    part = seeds.seed(p, spec, 'sine')
    sets = {each['path']: each['value'] for each in part['sets']}
    assert (sets['test.direction'], sets['test.path']) == ('down', 'every_down')
    assert sets['schedule.holds'][-1] == {'sweeps': 3}
    assert part['not_filled'] == []


# ---- each step -------------------------------------------------------------------------------


def test_an_unstated_amplitude_stops_until_a_person_says_what_it_is():
    p = Project('Sine')
    p.add('Table', level([5.0, 500.0], [1.0, 1.0], f'inherited table: {UNSTATED}'))
    with pytest.raises(ProtocolError, match='does not say whether its amplitudes are peak'):
        run(p, 'limit_sines', source='Table', statistic='envelope')
    name, views = made_by(p, 'limit_sines', source='Table', statistic='envelope', amplitude='rms')
    assert np.real(p[name].ordinate[0, 0]) == pytest.approx(2 ** 0.5)
    assert 'taken as RMS' in str(views)
    with pytest.raises(ProtocolError, match='every source says what it is'):
        run(p, 'limit_sines', source=name, statistic='envelope', amplitude='rms')


def test_channels_taken_as_one_are_counted_for_the_status():
    p = service()
    p.add('Second', level([5.0, 500.0], [1.0, 1.0], dof='2Z+'))
    made_by(p, 'limit_sines', source='Report', more='Second', statistic='envelope',
            derivation='Record')
    assert last(p)['quality'][0]['channels_pooled'] == {'1Z+': 1, '2Z+': 1}
    assert facts_of(p['Record'].steps)


def test_segments_are_typed_in_their_own_units_and_the_crossover_is_worked_out():
    p = service()
    _name, views = to_profile(p, shape='typed',
                              segments='5 Hz to: 0.25 in pk-pk\n2.5 g peak')
    # sqrt(2.5 / (0.0511 * 0.25)) = 13.99 Hz
    assert last(p)['quality'][0]['crossovers_hz'] == [pytest.approx(13.99, abs=0.01)]
    table = next(each for each in views if each.get('title') == 'Segments')
    assert [row[2] for row in table['rows']] == ['Displacement', 'Acceleration']


@pytest.mark.parametrize('segments, why', [
    ('0.25 in\n2.5 g', 'peak or peak to peak'), ('2.5', 'is not a segment'),
    ('2.5 V', 'no unit of displacement'), ('1 g', 'under the limit at'), ('', 'is blank')])
def test_a_segment_that_cannot_be_taken_is_refused_with_why_and_changes_nothing(segments, why):
    p = service()
    limit, _ = made_by(p, 'limit_sines', source='Report', statistic='envelope',
                       derivation='Record')
    before = (set(p), len(p['Record'].steps))
    with pytest.raises(ProtocolError, match=why):
        run(p, 'shape_sine', limit=limit, shape='typed', segments=segments, derivation='Record')
    assert (set(p), len(p['Record'].steps)) == before


def test_a_notch_by_hand_keeps_its_reason_and_a_missing_one_is_refused():
    p = service()
    profile, _ = to_profile(p)
    asked = {'source': profile, 'how': 'hand', 'center_hz': 100.0, 'width_hz': 20.0,
             'depth_db': 6.0, 'derivation': 'Record'}
    with pytest.raises(ProtocolError, match='say why'):
        run(p, 'notch_sine', **asked)
    made_by(p, 'notch_sine', **asked, why='Agreed with the structure\'s owner')
    (notch,) = last(p)['quality'][0]['notches']
    assert (notch['center_hz'], notch['width_hz'], notch['depth_db']) == (100.0, 20.0, 6.0)
    assert notch['reason'].startswith('Agreed') and found(p) == ['sine_notched']


def test_an_agents_notch_waits_for_a_person():
    p = service()
    profile, _ = to_profile(p)
    before = set(p)
    with pytest.raises(ProtocolError, match='A person accepts'):
        run(p, 'notch_sine', agent='Helper', source=profile, how='hand', center_hz=100.0,
            width_hz=20.0, depth_db=6.0, why='Resonance', derivation='Record')
    assert set(p) == before


def test_an_agent_raises_no_level_of_a_sweep_a_person_notched():
    p = service()
    profile, _ = to_profile(p)
    notched, _ = made_by(p, 'notch_sine', source=profile, how='hand', center_hz=100.0,
                         width_hz=20.0, depth_db=6.0, why='Agreed', derivation='Record')
    before = set(p)
    with pytest.raises(ProtocolError, match='for a person to loosen') as no:
        run(p, 'margin_sine', agent='Helper', source=notched, margin_db=3.0, derivation='Record')
    assert no.value.reason == 'person_only' and set(p) == before
    # what leaves the notch as deep goes, and a person may raise it
    made_by(p, 'sweep_sine', agent='Helper', source=notched, rate='2 oct/min', derivation='Record')
    made_by(p, 'margin_sine', source=notched, margin_db=3.0, derivation='Record')


def test_a_margin_on_a_notch_that_holds_a_response_says_it_no_longer_does():
    p = service()
    profile, _ = to_profile(p)
    notched, _ = made_by(p, 'notch_sine', source=profile, function='Transfer', channel='7Z+',
                         response_limit=10.0 * G, why='Limit load', derivation='Record')
    _raised, views = made_by(p, 'margin_sine', source=notched, margin_db=3.0, derivation='Record')
    assert 'the response is 3 dB over it' in str(views)


@pytest.mark.parametrize('given, why', [
    ({'function': ''}, 'name the frequency response'),
    ({'channel': ''}, 'type the limited channel'), ({'channel': '9Z+'}, 'none of them'),
    ({'response_limit': 1000.0 * G}, 'nothing is notched'),
    ({'center_hz': 50.0}, 'not used by a notch made to hold')])
def test_a_response_notch_that_cannot_be_made_is_refused_with_why(given, why):
    p = service()
    profile, _ = to_profile(p)
    with pytest.raises(ProtocolError, match=why):
        run(p, 'notch_sine', **{'source': profile, 'function': 'Transfer', 'channel': '7Z+',
                                'response_limit': 10.0 * G, 'why': 'Limit load', **given})


@pytest.mark.parametrize('rate', ['2', '2 oct', 'fast', '0 oct/min', '-1 Hz/s'])
def test_a_rate_without_its_unit_or_not_over_zero_is_refused(rate):
    p = service()
    profile, _ = to_profile(p)
    with pytest.raises(ProtocolError, match='rate'):
        run(p, 'sweep_sine', source=profile, rate=rate)


def test_a_margin_below_zero_waits_for_a_person():
    p = service()
    profile, _ = to_profile(p)
    with pytest.raises(ProtocolError, match='A person accepts'):
        run(p, 'margin_sine', source=profile, margin_db=-3.0, derivation='Record')


def test_a_profile_edited_since_keeps_its_points_and_none_of_its_segments():
    p = service()
    profile, _ = to_profile(p)
    p[profile].ordinate[...] *= 1.1
    name, _ = made_by(p, 'margin_sine', source=profile, margin_db=3.0)
    assert p.provenance[name]['params']['segments'] == []


# ---- the sweep against a resonance and against the module --------------------------------------


def swept(p, rate='2 oct/min', **given):
    profile, _ = to_profile(p)
    return made_by(p, 'sweep_sine', source=profile, rate=rate, derivation='Record', **given)


def the(p, kind):
    return next(each for entry in last(p)['quality'] for each in entry.get('findings', ())
                if each['kind'] == kind)


def test_every_swept_sine_says_how_sharp_a_resonance_it_builds():
    p = service()
    _spec, views = swept(p)
    said = the(p, 'sweep_reach')
    assert said['severity'] == 'note'
    low, high = said['details']['highest_q']
    assert (low, high) == (pytest.approx(12.3, abs=0.2), pytest.approx(133.9, abs=0.2))
    assert 'up to a Q of 12.3 at the lower end and up to a Q of 134 at the upper end' in said['effect']
    assert 'NTRS 20100021009' in said['effect']
    shown = rows(views, 'Swept sine specification')
    assert shown['Highest Q that reaches 95 %, at 5 Hz']['value'] == '12.3'
    assert last(p)['quality'][0]['sweep_reach']['article_q'] is None


@pytest.mark.parametrize('q, fast', [(10.0, False), (30.0, True), (400.0, True)])
def test_a_stated_q_passes_or_is_a_named_finding(q, fast):
    p = service()
    _spec, views = swept(p, article_q=q)
    row = rows(views, 'Swept sine specification')['Sweep rate for the Q stated']
    assert ('sweep_too_fast' in found(p)) == fast
    assert row['status'] == ('warn' if fast else 'pass')
    if fast:
        effect = the(p, 'sweep_too_fast')['effect']
        assert ('From 25.96 Hz up it reaches 95 %' in effect) == (q == 30.0)
        assert ('Nowhere in the band' in effect) == (q == 400.0)


def test_a_q_that_is_no_resonance_is_refused():
    with pytest.raises(ProtocolError, match='is no resonance'):
        swept(service(), article_q=0.4)


@pytest.mark.parametrize('given, tick, held', [
    ({'frequency_percent': 2.0}, 0.857, True),
    # 0.01 % of 5 Hz in 4.3 ms at 2 octaves a minute
    ({'frequency_percent': 0.01}, 0.00433, False),
    ({'frequency_percent': 0.01, 'frequency_hz': 0.5}, 0.0432, True),
    ({'frequency_percent': 0.001}, 0.000433, False)])
def test_a_frequency_tolerance_is_held_against_the_control_tick(given, tick, held):
    p = service()
    _spec, views = swept(p, **given)
    kept = last(p)['quality'][0]['frequency_tolerance']
    assert kept['longest_tick_s'] == pytest.approx(tick, rel=0.01)
    assert ('frequency_not_held' in found(p)) == (not held)
    row = rows(views, 'Swept sine specification')['Held by the Sine module']
    assert row['status'] == ('pass' if held else 'warn')
    if tick < 0.002:
        assert 'does not hold it either' in the(p, 'frequency_not_held')['effect']


def test_the_sheet_prints_the_frequency_tolerance_beside_the_amplitude_tolerance():
    p = service()
    spec, _ = swept(p, alarm_db=1.5, abort_db=3.0, frequency_percent=2.0, frequency_hz=0.5)
    accept_no_check(p)
    run(p, 'issue_derivation', derivation='Record', specification=spec, by='A. Person',
        with_open=True)
    told = '\n'.join(block['text'] for block in derivation_blocks(p) if block['kind'] == 'text')
    assert '±2 %, or ±0.5 Hz where that is wider' in told


# ---- one control per axis ----------------------------------------------------------------------


def test_several_controls_are_refused_with_what_to_do():
    p = service()
    both = SineLevel(np.array([5.0, 500.0]), np.ones((2, 2)), response_dof=['1Z+', '2Z+'],
                     ordinate_dim=['acceleration'] * 2, comment=['', ''])
    p.add('Both', both)
    for verb, given in (('shape_sine', {'limit': 'Both'}), ('margin_sine', {'source': 'Both',
                        'margin_db': 3.0}), ('sweep_sine', {'source': 'Both', 'rate': '1 Hz/s'})):
        with pytest.raises(ProtocolError, match='2 controls, 1Z\\+, 2Z\\+.*one control per axis.*'
                                                'an event of its own'):
            run(p, verb, **given)
    made, _ = made_by(p, 'shape_sine', limit='Both', dof='2Z+')
    assert list(p[made].response_dof) == ['2Z+']


# ---- answers carried from an earlier step ------------------------------------------------------


def test_a_profile_with_no_control_named_is_written_at_the_location_of_the_event():
    def swept_at(location):
        p = Project('Sine')
        p.add('Report', document())
        p['Report'].response_dof = ['']
        run(p, 'new_environment', name='Life')
        run(p, 'add_environment_event', event='Rotor', kind='sine', duration_s=60.0,
            location=location)
        run(p, 'add_environment_source', event='Rotor', source='Report', source_class='table')
        run(p, 'start_derivation', event='Rotor', name='Record')
        limit, _ = made_by(p, 'limit_sines', source='Report', statistic='envelope',
                           derivation='Record')
        profile, _ = made_by(p, 'shape_sine', limit=limit, derivation='Record')
        made, _ = made_by(p, 'sweep_sine', source=profile, rate='2 oct/min', derivation='Record')
        return p, made

    p, made = swept_at('12z+')
    assert list(p[made].response_dof) == ['12Z+']
    assert last(p)['params']['dof'] == '12Z+' and last(p)['chosen']['dof'] == {'by': 'default'}
    # a location in words is no DOF, and the field is needed
    with pytest.raises(ProtocolError, match='names no control point') as error:
        swept_at('Forward deck')
    assert error.value.detail['param'] == 'dof'


def test_a_sweep_done_again_keeps_what_the_step_before_was_told():
    p = service()
    swept(p, direction='both', sweeps=4, alarm_db=1.5, abort_db=3.0, frequency_percent=2.0)
    before = last(p)
    profile = before['reads'][0]['name']
    views = run(p, 'sweep_sine', agent='Helper', source=profile, sweeps=2, derivation='Record')
    step = last(p)
    assert step['params'] == {**before['params'], 'sweeps': 2}
    # who chose each value is who chose it then
    assert step['chosen']['rate'] == before['chosen']['rate']
    assert step['chosen']['sweeps'] != before['chosen']['sweeps']
    told = rows(views, next(each['title'] for each in views
                            if str(each.get('title')).startswith('Carried from step')))
    assert told['Sweep rate, with its unit']['value'] == '2 oct/min'
    assert 'Sweeps at full level' not in told and 'Carried from step' in step['note']


def test_a_margin_and_its_reason_are_carried_together_and_never_put_on_twice():
    p = service()
    profile, _ = to_profile(p)
    made_by(p, 'margin_sine', source=profile, margin_db=3.0, why='Qualification',
            derivation='Record')
    run(p, 'margin_sine', source=profile, derivation='Record')
    assert (last(p)['params']['margin_db'], last(p)['params']['why']) == (3.0, 'Qualification')
    run(p, 'margin_sine', source=profile, margin_db=6.0, derivation='Record')
    assert last(p)['params']['why'] == '', 'a reason is that of the margin it was given for'
    with pytest.raises(ProtocolError, match='type the margin'):
        run(p, 'margin_sine', source=last(p)['produced'][0]['name'], derivation='Record')


def test_nothing_is_carried_where_nobody_said_it():
    p = service()
    profile, _ = to_profile(p)
    for verb, why in (('margin_sine', 'type the margin'), ('sweep_sine', 'type the sweep rate')):
        with pytest.raises(ProtocolError, match=why):
            run(p, verb, source=profile, derivation='Record')


def test_a_shape_chosen_leaves_the_segments_typed_before():
    p = service()
    limit = to_profile(p, shape='typed', segments='5 Hz to: 0.25 in pk-pk\n2.5 g peak') and \
        last(p)['reads'][0]['name']
    kept = {row[1]: row[2] for row in kept_values.rows(p, 'Record') if row[5] == limit}
    assert kept == {'shape': 'typed', 'segments': '5 Hz to: 0.25 in pk-pk\n2.5 g peak'}, \
        'the form opens on what would run'
    # said of those the step it takes the place of was made with, though a form sends none
    for shape, sent, said in (('a', {}, True), ('dva', {}, False),
                              ('da', {'segments': '2.5 g peak'}, True)):
        views = run(p, 'shape_sine', limit=limit, shape=shape, derivation='Record', **sent)
        step = last(p)
        assert (step['params']['shape'], step['params']['segments']) == (shape, '')
        assert ('was not used' in str(views), 'was not used' in step['note']) == (said,) * 2
    # segments with no choice made are asked about still
    with pytest.raises(ProtocolError, match='choose it there'):
        run(p, 'shape_sine', limit=limit, segments='2.5 g peak')


def test_a_profile_far_over_its_limit_is_told_what_its_forms_have():
    p = service()
    to_profile(p, shape='typed', segments='100 g peak')
    ((found_,),) = [entry['findings'] for entry in last(p)['quality'] if 'findings' in entry]
    ways = ' '.join(ways_out(SpecifyFinding.of(found_['kind'], actions=tuple(found_['actions']))))
    assert found_['kind'] == 'profile_overshoot' and 'band the profile covers' not in ways
    band = [each.called for each in (ops_specify_sine.LOW, ops_specify_sine.HIGH)]
    assert all(f'"{each}"' in ways for each in (*band, ops_specify_sine.SHAPE.label))


# ---- a measured sweep ------------------------------------------------------------------------


def measured(levels=(20.0, 30.0), rate=4.0, down=False, seconds=1.5, noise=0.05, dofs=('1Z+',),
             fs=1024.0, seed=4):
    """Records of a log sweep from 10 to 80 Hz that begins after `seconds` of quiet, its peak
    going from the first level to the second in a straight line over the octaves."""
    lasts = 60.0 * 3.0 / rate
    t = np.arange(0.0, lasts + 2 * seconds, 1.0 / fs)
    into = np.clip(t - seconds, 0.0, lasts)
    k, start = rate * np.log(2.0) / 60.0 * (-1 if down else 1), 80.0 if down else 10.0
    phase = 2.0 * np.pi * start * np.expm1(k * into) / k
    level = levels[0] + (levels[1] - levels[0]) * into / lasts
    on = (t >= seconds) & (t <= seconds + lasts)
    rng = np.random.default_rng(seed)
    x = np.array([on * level * np.sin(phase) + noise * rng.standard_normal(t.size)
                  for _dof in dofs])
    return TimeHistory(t, x, response_dof=list(dofs), ordinate_dim=['acceleration'] * len(dofs))


SWEPT = {'low_hz': 10.0, 'high_hz': 80.0, 'rate': '4 oct/min'}


def with_records(*names, **given):
    p = Project('Sine')
    run(p, 'new_environment', name='Life')
    run(p, 'add_environment_event', event='Rotor', kind='sine', duration_s=60.0)
    for k, name in enumerate(names):
        p.add(name, measured(seed=k, **given))
        run(p, 'add_environment_source', event='Rotor', source=name, source_class='field')
    run(p, 'start_derivation', event='Rotor', name='Record')
    return p


@pytest.mark.parametrize('down', [False, True])
@pytest.mark.parametrize('onset', [0.0, 1.5])
def test_a_measured_sweep_of_known_level_is_read_at_that_level(down, onset):
    p = with_records('Run 1', down=down)
    made, views = made_by(p, 'track_sweep', source='Run 1', **SWEPT, onset_s=onset,
                          direction='down' if down else 'up', derivation='Record')
    level = p[made]
    f, a = np.asarray(level.abscissa), np.abs(level.ordinate[0])
    octaves = np.log2(f / 10.0) / 3.0
    known = 20.0 + 10.0 * (1.0 - octaves if down else octaves)
    inside = (f > 11.0) & (f < 75.0)
    assert np.max(np.abs(a[inside] / known[inside] - 1.0)) < 0.02
    kept = last(p)['quality'][0]['tracked_sweep']
    assert (kept['rate'], kept['unit'], kept['channel']) == (4.0, 'oct/min', '1Z+')
    assert kept['read_from_s'] == pytest.approx(1.5, abs=0.3)
    assert kept['power_in_the_sweep'] > 0.98 and not found(p)
    assert last(p)['stage'] == 'reduce'
    assert rows(views, 'Tracked sweep')['Least power in the sweep']['status'] == 'pass'


def test_a_measured_sweep_goes_on_to_a_specification_and_replays():
    p = with_records('Run 1', 'Run 2')
    run(p, 'screen_data', source='Run 1', more='Run 2', derivation='Record')
    seen = [each['name'] for each in last(p)['produced']]
    run(p, 'track_sweep', source=seen[0], more=seen[1], **SWEPT, derivation='Record')
    made = [each['name'] for each in last(p)['produced']]
    assert len(made) == 2 and len(p['Record'].steps) == 2
    limit, _ = made_by(p, 'limit_sines', source=made[0], more=made[1], statistic='envelope',
                       derivation='Record')
    profile, _ = made_by(p, 'shape_sine', limit=limit, derivation='Record')
    spec, _ = made_by(p, 'sweep_sine', source=profile, rate='2 oct/min', derivation='Record')
    accept_no_check(p)
    run(p, 'issue_derivation', derivation='Record', specification=spec, by='A. Person',
        with_open=True)
    from hertzforge.core.derivation import replay

    assert replay(p, p['Record'])['identical']


def test_a_sweep_that_is_not_the_records_own_is_a_finding():
    p = with_records('Run 1')
    made_by(p, 'track_sweep', source='Run 1', low_hz=10.0, high_hz=80.0, rate='6 oct/min',
            derivation='Record')
    assert found(p) == ['sweep_not_followed']


@pytest.mark.parametrize('given, why', [
    ({'low_hz': 0.0}, 'does not say what sweep it holds'), ({'rate': ''}, 'type the sweep rate'),
    ({'channel': '9Z+'}, 'no channel 9Z'),
    ({'fixed': 2.0, 'proportional': 20.0}, 'are both set')])
def test_a_sweep_that_cannot_be_read_is_refused_with_why(given, why):
    p = with_records('Run 1')
    before = (set(p), len(p['Record'].steps))
    with pytest.raises(ProtocolError, match=why):
        run(p, 'track_sweep', source='Run 1', derivation='Record', **{**SWEPT, **given})
    assert (set(p), len(p['Record'].steps)) == before


def test_several_controls_are_refused_at_reduce_with_what_to_do():
    p = with_records('Run 1', dofs=('1Z+', '2Z+'))
    with pytest.raises(ProtocolError, match='one control per axis.*an event of its own'):
        run(p, 'track_sweep', source='Run 1', derivation='Record', **SWEPT)
    made, _ = made_by(p, 'track_sweep', source='Run 1', channel='2Z+', derivation='Record', **SWEPT)
    assert list(p[made].response_dof) == ['2Z+']


def test_a_record_with_missing_samples_is_refused_and_a_simulated_one_stays_marked():
    p = with_records('Run 1')
    gone = measured()
    gone.ordinate[0, 9000:9010] = np.nan
    p.add('Gone', gone)
    with pytest.raises(ProtocolError, match='missing samples'):
        run(p, 'track_sweep', source='Gone', **SWEPT)
    pretend = measured()
    pretend.source = 'simulated'
    p.add('Model run', pretend)
    made, _ = made_by(p, 'track_sweep', source='Model run', **SWEPT)
    assert p[made].source == 'simulated'


# ---- Run All Stages ----------------------------------------------------------------------------


def ran(p, keep=True):
    views = run(p, 'run_all_stages', derivation='Record', keep=keep)
    return rows(views, 'Record'), [step['operation'].removeprefix('project.')
                                   for step in p['Record'].steps]


def tracked(p, **given):
    """The sweep read in what Screen has just left, which is returned."""
    seen = [each['name'] for each in last(p)['produced']]
    run(p, 'track_sweep', source=seen[0], more=seen[1], derivation='Record', **given)
    return seen


def test_run_all_stages_stops_where_nobody_said_the_answer():
    p = with_records('Run 1', 'Run 2')
    said, steps = ran(p)
    assert steps == ['screen_data'] and said['Stopped at']['value'] == 'Reduce'
    assert 'what sweep the records hold' in said['Why']['value']
    tracked(p, **SWEPT)
    listed, _ = ran(p, keep=False)
    said, steps = ran(p)
    assert steps == ['screen_data', 'track_sweep', 'limit_sines', 'shape_sine']
    assert said['Stopped at']['value'] == listed['Stopped at']['value'] == 'Margin and duration'
    assert said['Why']['value'] == listed['Why']['value'] == 'No rule chooses a margin.'


@pytest.mark.parametrize('margin', [True, False])
def test_run_all_stages_goes_on_with_what_was_answered_before(margin):
    p = with_records('Run 1', 'Run 2')
    ran(p)
    screened = tracked(p, **SWEPT)
    ran(p)
    profile = last(p)['produced'][0]['name']
    if margin:
        profile, _ = made_by(p, 'margin_sine', source=profile, margin_db=3.0, why='Qualification',
                             derivation='Record')
        said, _steps = ran(p)
        assert said['Why']['value'] == 'No rule chooses a sweep rate.'
    made_by(p, 'sweep_sine', source=profile, rate='2 oct/min', sweeps=2, derivation='Record')
    was = dict(last(p)['params'])
    # the sweep read through another band: every stage after it is to be done again
    run(p, 'track_sweep', source=screened[0], more=screened[1], proportional=30.0,
        derivation='Record')
    said, steps = ran(p)
    assert said['Stopped at']['value'] == 'Check and issue'
    assert ('margin_sine' in steps) == margin and 'notch_sine' not in steps
    again = last(p)
    assert again['operation'] == 'project.sweep_sine'
    assert (again['params']['rate'], again['params']['sweeps']) == (was['rate'], 2)
    assert again['chosen']['rate']['by'] == 'person'
    assert 'Run by Run All Stages.' in again['note'] and 'Carried from step' in again['note']


def test_the_next_revision_takes_the_answers_of_the_one_before():
    p = with_records('Run 1', 'Run 2')
    ran(p)
    tracked(p, **SWEPT)
    ran(p)
    spec, _ = made_by(p, 'sweep_sine', source=last(p)['produced'][0]['name'], rate='2 oct/min',
                      sweeps=2, derivation='Record')
    accept_no_check(p)
    run(p, 'issue_derivation', derivation='Record', specification=spec, by='A. Person',
        with_open=True)
    before = set(p)
    run(p, 'start_derivation', environment='Life', event='Rotor', revises='Record',
        steps_kept='1', by='A. Person')
    (name,) = set(p) - before
    views = run(p, 'run_all_stages', derivation=name, keep=True)
    steps = p[name].steps
    assert [step['operation'].removeprefix('project.') for step in steps] == [
        'screen_data', 'track_sweep', 'limit_sines', 'shape_sine', 'sweep_sine'], str(views[0])
    assert steps[1]['params']['rate'] == '4 oct/min' and steps[4]['params']['sweeps'] == 2
    assert 'of revision A' in steps[1]['note']


def test_a_report_says_what_was_read_of_a_measured_sweep_with_its_unit():
    p = with_records('Run 1')
    run(p, 'screen_data', source='Run 1', derivation='Record')
    run(p, 'track_sweep', source=last(p)['produced'][0]['name'], **SWEPT, derivation='Record')
    (level,) = [each['name'] for each in last(p)['produced']]
    limit, _ = made_by(p, 'limit_sines', source=level, statistic='envelope', derivation='Record')
    profile, _ = made_by(p, 'shape_sine', limit=limit, derivation='Record')
    spec, _ = made_by(p, 'sweep_sine', source=profile, rate='2 oct/min',
                      frequency_percent=2.0, derivation='Record')
    accept_no_check(p)
    run(p, 'issue_derivation', derivation='Record', specification=spec, by='A. Person',
        with_open=True)
    text = '\n'.join(in_units(block['text'], SYSTEMS['m-kg-N-s (g)'])
                     for block in derivation_blocks(p) if block['kind'] == 'text')
    quality = text.split('### Data Quality')[1].split('###')[0]
    assert 'the sweep of `1Z+` read from' in quality and 'follows the sweep' in quality
    assert '; tolerance on frequency ±2 % |' in text
    assert re.search(r'largest peak [\d.]+ g\b', quality)
    # the finding says what the sweep lets a resonance reach, and nobody stated a tolerance
    assert 'sweep reach' not in quality and 'none dB' not in quality
    assert 'What the sweep lets a resonance reach' in text


# ---- what a limit and a notch do not have ------------------------------------------------------


def findings(p):
    return [each for held in last(p)['quality'] for each in held.get('findings', ())]


def one_table(p, name, f, a, dof='1Z+'):
    p.add(name, level(f, a, dof=dof))
    return name


def _limited(p, low, high):
    run(p, 'limit_sines', source='Whole', more='Short', statistic='envelope', band_low=low,
        band_high=high, derivation='Record')
    return {each['kind']: each for each in findings(p) if each['kind'].startswith('curve_')}


@pytest.mark.parametrize('low, high', [
    (39.996, 80.004), (40.0, 80.0), (40.0, 123.456), (12.3456, 80.0)])
def test_the_edges_of_a_missing_band_typed_as_they_are_printed_clear_it(low, high):
    p, middle = service(), (low * high) ** 0.5
    one_table(p, 'Whole', [5.0, 500.0], [1.0, 1.0])
    one_table(p, 'Short', [10.0, low, middle, high, 200.0], [2.0, 2.0, np.nan, 2.0, 2.0])
    said = _limited(p, 0.0, 0.0)['curve_with_hole']
    named = SpecifyFinding.from_dict(said).describe()
    for words in (said['effect'], named):
        printed = re.search(r'([\d.]+) to ([\d.]+) Hz', words)
        assert 'curve_with_hole' not in _limited(p, float(printed[2]), 200.0), words
        assert 'curve_with_hole' not in _limited(p, 10.0, float(printed[1])), words


@pytest.mark.parametrize('ends', [(10.0004, 199.996), (10.0, 200.0), (10.4999, 199.51)])
def test_the_band_every_source_covers_typed_as_it_is_printed_clears_it(ends):
    p = service()
    one_table(p, 'Whole', [5.0, 500.0], [1.0, 1.0])
    one_table(p, 'Short', [*ends], [2.0, 2.0])
    said = _limited(p, 5.0, 500.0)['curve_short_of_band']
    printed = re.search(r'([\d.]+) to ([\d.]+) Hz', said['effect'])
    assert 'curve_short_of_band' not in _limited(p, float(printed[1]), float(printed[2]))


def test_a_limit_over_one_swept_level_is_that_level():
    p = service()
    f = np.geomspace(10.0, 210.0, 400)
    a = np.full(400, 10.0)
    a[f > 200.0] = 1e-15                # what a filter reads past the end of a sweep
    one_table(p, 'Swept', f, a)
    made, _ = made_by(p, 'limit_sines', source='Swept', statistic='envelope', derivation='Record')
    assert np.max(np.real(p[made].ordinate)) == pytest.approx(10.0)


def test_a_source_short_of_the_band_and_one_with_a_hole_are_findings():
    p = service()
    one_table(p, 'Whole', [5.0, 500.0], [1.0, 1.0])
    one_table(p, 'Short', [10.0, 40.0, 60.0, 80.0, 200.0], [2.0, 2.0, np.nan, 2.0, 2.0])
    run(p, 'limit_sines', source='Whole', more='Short', statistic='envelope',
        derivation='Record')
    held = {each['kind']: each for each in findings(p)}
    short, hole = held['curve_short_of_band'], held['curve_with_hole']
    assert short['record_name'] == 'Short' and short['severity'] == 'look'
    assert short['measured'] == pytest.approx(100 * np.log(20) / np.log(100))
    assert hole['bands'] == [[40.0, 80.0]] and '40 to 80 Hz' in hole['effect']
    assert hole['details']['facts'] == {'missing_hz': [[40.0, 80.0]], 'limit_hz': [10.0, 200.0]}
    # a band asked past every source is read as far as they go, and said of each
    run(p, 'limit_sines', source='Whole', more='Short', statistic='envelope', band_low=2.0,
        band_high=100.0, derivation='Record')
    assert [each['record_name'] for each in findings(p)
            if each['kind'] == 'curve_short_of_band'] == ['Whole', 'Short']


def test_the_ways_out_of_a_source_that_does_not_reach_do_what_they_say():
    p = service()
    one_table(p, 'Whole', [5.0, 500.0], [1.0, 1.0])
    one_table(p, 'Short', [10.0, 40.0, 60.0, 80.0, 200.0], [2.0, 2.0, np.nan, 2.0, 2.0])

    def limit(low, high):
        run(p, 'limit_sines', source='Whole', more='Short', statistic='envelope',
            band_low=low, band_high=high, derivation='Record')
        return p[last(p)['produced'][0]['name']].abscissa, {
            each['kind']: ways_out(SpecifyFinding.from_dict(each)) for each in findings(p)}

    _f, ways = limit(0.0, 0.0)
    assert ways['curve_short_of_band'] == [
        'Set the band the limit is taken over to one every source covers.']
    assert ways['curve_with_hole'] == [
        'Set the band the limit is taken over to one side of the missing band.']
    # a band every source covers
    _f, ways = limit(10.0, 200.0)
    assert 'curve_short_of_band' not in ways
    assert 'curve_with_hole' in ways
    # and one side of the hole, which the limit then does not span
    f, ways = limit(80.0, 200.0)
    assert (f[0], f[-1]) == pytest.approx((80.0, 200.0))
    assert not [kind for kind in ways if kind.startswith('curve_')]
    # part of the hole is in this one
    assert [kind for kind in limit(70.0, 200.0)[1] if kind.startswith('curve_')] == [
        'curve_with_hole']


def test_a_hole_outside_the_band_of_the_limit_is_a_fact_of_the_step_and_no_finding():
    p = service()
    one_table(p, 'Whole', [5.0, 500.0], [1.0, 1.0])
    one_table(p, 'Holed', [5.0, 20.0, 30.0, 40.0, 60.0, 80.0, 500.0],
              [2.0, 2.0, np.nan, 2.0, np.nan, 2.0, 2.0])
    run(p, 'limit_sines', source='Whole', more='Holed', statistic='envelope', band_low=100.0,
        band_high=400.0, derivation='Record')
    assert not [each for each in findings(p) if each['kind'].startswith('curve_')]
    (fact,) = facts_of(p['Record'].steps)
    assert (fact['record'], fact['fact']) == ('Holed', 'holes_outside_band')
    assert fact['value'] == [{'channel': '1Z+', 'missing_hz': [[20.0, 40.0], [40.0, 80.0]]}]
    assert '20 to 40, 40 to 80 Hz' in fact['said'] and fact['said'] in last(p)['note']
    # one inside the band is the finding, and the other the fact
    run(p, 'limit_sines', source='Whole', more='Holed', statistic='envelope', band_low=50.0,
        band_high=400.0, derivation='Record')
    (hole,) = [each for each in findings(p) if each['kind'].startswith('curve_')]
    assert hole['bands'] == [[40.0, 80.0]]
    (fact,) = [each for each in facts_of(p['Record'].steps) if each['step'] == len(
        p['Record'].steps)]
    assert fact['value'][0]['missing_hz'] == [[20.0, 40.0]]


def test_different_channels_in_one_limit_need_a_look():
    p = service()
    one_table(p, 'Second', [5.0, 500.0], [1.0, 1.0], dof='2Z+')
    made_by(p, 'limit_sines', source='Report', more='Second', statistic='envelope',
            derivation='Record')
    (put,) = [each for each in findings(p) if each['kind'] == 'channels_as_one']
    assert put['severity'] == 'look' and put['details']['facts']['channels'] == ['1Z+', '2Z+']
    assert '1Z+, 2Z+' in put['channel_name']


def test_a_notch_says_where_the_response_is_not_judged():
    p = service()
    one_table(p, 'Flat', [5.0, 2000.0], [20.0, 20.0])
    limit, _ = made_by(p, 'limit_sines', source='Flat', statistic='envelope', derivation='Record')
    profile, _ = made_by(p, 'shape_sine', limit=limit, derivation='Record')
    p.add('Reach', Frf(np.array([100.0, 200.0, 300.0, 500.0]),
                       np.array([[10.0, 1.0, 1.0, 1.0]], complex),
                       response_dof=['9Z+'], reference_dof=['1Z+'],
                       ordinate_dim=['acceleration/acceleration']))
    made, _ = made_by(p, 'notch_sine', source=profile, how='response', function='Reach',
                          response_limit=20.0, why='Part limit', derivation='Record')
    (put,) = [each for each in findings(p) if each['kind'] == 'notch_not_judged']
    assert put['bands'] == [[5.0, 100.0], [500.0, 2000.0]] and put['severity'] == 'look'
    assert 'steps down' in put['effect'] and '100 Hz' in put['effect']
    f, a = p[made].abscissa, np.real(np.ravel(p[made].ordinate[0]))
    assert np.interp([20.0, 60.0], f, a) == pytest.approx([20.0, 20.0])


def test_a_source_short_by_less_than_a_line_of_the_limit_is_no_finding():
    p = with_records('Run 1')
    run(p, 'track_sweep', source='Run 1', derivation='Record', **SWEPT)
    tracked = last(p)['produced'][0]['name']
    assert last(p)['quality'][0]['tracked_sweep']['covers_hz'][0] > 10.0
    one_table(p, 'Table', [10.0, 80.0], [30.0, 30.0])
    run(p, 'limit_sines', source='Table', more=tracked, statistic='envelope', derivation='Record')
    assert 'curve_short_of_band' not in {each['kind'] for each in findings(p)}


# ---- what a tracked sweep does not have ---------------------------------------------------------


def screened_with_a_gap(p, name, first, last, fill=0.0):
    """The record screened with samples lost between two times, holding `fill` there."""
    t = p[name].abscissa
    p[name].ordinate[0, (t >= first) & (t < last)] = np.nan
    run(p, 'screen_data', source=name, derivation='Record')
    (seen,) = [each['name'] for each in last_step(p)['produced']]
    held = screen_of(p[seen])
    lost = ~np.isfinite(p[seen].ordinate[0])
    p[seen].ordinate[0, lost] = fill
    # the same screen of the same record, whatever its masked samples hold
    again = with_screen(p[seen], held)
    p[seen].comment[:] = again.comment
    assert screen_of(p[seen]) is not None and lost.any()
    return seen


def last_step(p):
    return p['Record'].steps[-1]


def test_masked_samples_of_a_sweep_are_not_read_as_its_level():
    read = {}
    for fill in (0.0, 1e6, np.nan):
        p = with_records('Run 1')
        seen = screened_with_a_gap(p, 'Run 1', 20.0, 21.0, fill)
        run(p, 'track_sweep', source=seen, derivation='Record', **SWEPT)
        made = last_step(p)['produced'][0]['name']
        read[str(fill)] = p[made]
        kinds = {each['kind']: each for each in findings(p)}
        (low, high), = kinds['masked_not_read']['bands']
        # 18.5 s into the sweep at 4 octaves a minute, and one second on
        at = 10.0 * 2.0 ** (18.5 * 4.0 / 60.0)
        assert low < at < high < 1.35 * at
        assert 'masked' in last_step(p)['note'] and 'left out' in last_step(p)['note']
    f, a = read['0.0'].abscissa, np.abs(read['0.0'].ordinate[0])
    lost = np.isnan(a)
    assert lost.any() and np.array_equal(f[lost] > low, np.full(lost.sum(), True))
    known = 20.0 + 10.0 * np.log2(f / 10.0) / 3.0
    inside = ~lost & (f > 11.0) & (f < 75.0)
    assert np.max(np.abs(a[inside] / known[inside] - 1.0)) < 0.03
    for other in ('1000000.0', 'nan'):
        assert np.array_equal(np.abs(read[other].ordinate[0]), a, equal_nan=True)


def test_a_few_masked_samples_cost_no_line():
    p = with_records('Run 1')
    seen = screened_with_a_gap(p, 'Run 1', 20.0, 20.0005)
    run(p, 'track_sweep', source=seen, derivation='Record', **SWEPT)
    assert 'masked_not_read' not in [each['kind'] for each in findings(p)]
    assert 'masked' in last_step(p)['note']


def test_a_channel_screen_data_left_out_is_not_tracked():
    p = with_records('Run 1')
    p['Run 1'].ordinate[0, :] = 0.0
    run(p, 'screen_data', source='Run 1', derivation='Record')
    seen = last_step(p)['produced'][0]['name']
    with pytest.raises(ProtocolError, match='Screen Data left'):
        run(p, 'track_sweep', source=seen, derivation='Record', **SWEPT)


@pytest.mark.parametrize('noise', [0.0, 0.05])
def test_a_sweep_read_past_its_end_is_said(noise):
    p = with_records('Run 1', noise=noise)
    run(p, 'track_sweep', source='Run 1', derivation='Record', low_hz=10.0, high_hz=84.0,
        rate='4 oct/min')
    (put,) = findings(p)
    assert put['kind'] == 'sweep_past_its_end' and put['severity'] == 'look'
    (low, high), = put['bands']
    assert low == pytest.approx(80.0, rel=0.01) and high == pytest.approx(84.0, rel=1e-3)
    assert 'type the ends' in put['effect']


def test_an_end_of_a_sweep_under_the_noise_is_not_called_past_its_end():
    p = with_records('Run 1', noise=0.0)
    record = p['Run 1']
    t = np.asarray(record.abscissa)
    # the response falls away over the last of the sweep, and the noise does not
    at = 10.0 * 2.0 ** (np.clip(t - 1.5, 0.0, 45.0) * 4.0 / 60.0)
    record.ordinate[0] *= np.where(at > 70.0, 0.05, 1.0)
    record.ordinate[0] += 2.0 * np.random.default_rng(1).standard_normal(t.size)
    run(p, 'track_sweep', source='Run 1', derivation='Record', **SWEPT, onset_s=1.5)
    (put,) = findings(p)
    assert put['kind'] == 'sweep_under_noise' and put['severity'] == 'look'
    (low, high), = put['bands']
    assert 69.0 < low < 76.0 and high == pytest.approx(80.0, rel=0.02)
    assert 'the sweep runs' in put['effect'] and 'type the ends' not in put['effect']


@pytest.mark.parametrize('down', [False, True])
def test_the_ends_stated_of_a_sweep_are_the_ends_of_its_level_and_of_the_specification(down):
    p = with_records('Run 1', down=down)
    made, _ = made_by(p, 'track_sweep', source='Run 1', **SWEPT, derivation='Record',
                      direction='down' if down else 'up')
    f = np.asarray(p[made].abscissa)
    assert (f.min(), f.max()) == (10.0, 80.0)
    step = last(p)
    covers = step['quality'][0]['tracked_sweep']['covers_hz']
    assert 10.0 < covers[0] < 10.5 or 76.0 < covers[1] < 80.0
    assert 'the first and the last line read' in step['note'] and not findings(p)
    assert [each['to_hz'] for each in step['quality'][0]['ends_held']]
    limit, _ = made_by(p, 'limit_sines', source=made, statistic='envelope', derivation='Record')
    assert (p[limit].abscissa[0], p[limit].abscissa[-1]) == pytest.approx((10.0, 80.0))


@pytest.mark.parametrize('second', ['up', 'down'])
def test_a_second_sweep_in_the_record_is_found_and_said_until_one_is_chosen(second):
    p = with_records('Run 1')
    one, two = measured(levels=(20.0, 20.0)), measured(levels=(10.0, 10.0), down=second == 'down')
    x = np.concatenate([one.ordinate[0], two.ordinate[0]])
    whole = TimeHistory(np.arange(x.size) / 1024.0, [x], response_dof=['1Z+'],
                        ordinate_dim='acceleration')
    p.add('Both', whole)
    run(p, 'track_sweep', source='Both', derivation='Record', **SWEPT)
    (put,) = findings(p)
    assert (put['kind'], put['severity']) == ('several_sweeps', 'look')
    assert put['details']['facts']['read'] == ['up', pytest.approx(1.5, abs=0.05)]
    ((way, at),) = put['details']['facts']['others']
    assert way == second and at == pytest.approx(one.ordinate.shape[1] / 1024.0 + 1.5, abs=0.05)
    # the start typed is the choice, and the sweep there is the one read
    run(p, 'track_sweep', source='Both', derivation='Record', **SWEPT, onset_s=at,
        direction=second)
    assert findings(p) == []
    made = last_step(p)['produced'][0]['name']
    assert np.median(np.abs(p[made].ordinate)) == pytest.approx(10.0, rel=0.02)


def test_tracking_reports_its_progress_and_stops_when_cancelled():
    p = with_records('Run 1')
    told = []
    op_progress.running_with(
        lambda done, total: told.append((done, total)),
        lambda: run(p, 'track_sweep', source='Run 1', **SWEPT))
    assert told[-1][0] == told[-1][1] > 1

    def stop(done, _total):
        if done:
            raise Cancelled

    before = set(p)
    with pytest.raises(Cancelled):
        op_progress.running_with(
            stop, lambda: run(p, 'track_sweep', source='Run 1', derivation='Record', **SWEPT))
    assert set(p) == before and not p['Record'].steps


# ---- one record, and what of the event a limit leaves out ---------------------------------------


def test_one_record_makes_a_limit_with_the_form_as_it_opens_and_says_what_it_leaves_out():
    p = with_records('Run 1')
    one_table(p, 'Survey', [10.0, 80.0], [30.0, 30.0])
    run(p, 'add_environment_source', event='Rotor', source='Survey', source_class='table')
    run(p, 'track_sweep', source='Run 1', derivation='Record', **SWEPT)
    tracked = last(p)['produced'][0]['name']
    limit, _ = made_by(p, 'limit_sines', source=tracked, derivation='Record')
    step = last(p)
    assert step['params']['statistic'] == 'envelope' and step['chosen']['statistic'] == {'by': 'default'}
    assert 'One record has no scatter' in step['note']
    assert 'Survey of the event is left out' in step['note']
    assert np.max(p[limit].ordinate) == pytest.approx(np.nanmax(np.abs(p[tracked].ordinate)))
    # with the table in it there is nothing left out, and the statistic is the form's
    run(p, 'limit_sines', source=tracked, more='Survey', derivation='Record')
    assert 'left out' not in last(p)['note']
    assert last(p)['params']['statistic'] == 'tolerance'


def test_a_tolerance_limit_a_person_picks_over_one_record_still_asks_for_the_scatter():
    p = with_records('Run 1')
    run(p, 'track_sweep', source='Run 1', derivation='Record', **SWEPT)
    tracked = last(p)['produced'][0]['name']
    with pytest.raises(ProtocolError, match='no scatter to estimate'):
        run(p, 'limit_sines', source=tracked, statistic='tolerance', derivation='Record')
