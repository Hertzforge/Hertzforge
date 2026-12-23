"""Check and issue: the open findings of a derivation, whether a station can run what it made, an
issued specification taken to each module that runs one, and what an environment will issue."""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import (
    HARDWARE,
    SIM,
    Specification,
    TimeHistory,
    TransientSpecification,
)
from hertzforge.core.environment import content_hash
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.io import seeds
from hertzforge.io import setup_convert as sc
from hertzforge.service import agent_levels
from hertzforge.service import ops_specify_issue as issue_ops
from hertzforge.service.protocol import ProtocolError

from .conftest import wire_views
from .test_environment_ops import run
from .test_seeds import SOURCES, _mixed_tones

G = 9.80665
FEASIBILITY = 'project.check_feasibility'


def table(view):
    return [dict(zip(view['columns'], row, strict=True)) for row in view['rows']]


def unchanged(project):
    """Everything a looking operation could have changed."""
    return ({name: content_hash(obj) for name, obj in project.items()},
            [list(group.get('members') or []) for group in project.object_groups])


def life_of(kind='random', source='Flight', label=HARDWARE):
    """A project with an event, its source and an open record."""
    p = Project('Issue')
    t = np.arange(256) / 256.0
    record = TimeHistory(t, np.sin(2 * np.pi * 20.0 * t)[np.newaxis], response_dof=['1Z+'],
                         ordinate_dim=['acceleration'], ordinate_unit=['m/s**2'])
    record.source = label
    p.add(source, record)
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='Event', kind=kind, duration_s=10.0)
    run(p, 'project.add_environment_source', event='Event', source=source, source_class='field')
    run(p, 'project.start_derivation', event='Event', name='Record')
    return p


def issued_from(module, reads=()):
    """The module's source object of `test_seeds`, issued through a derivation."""
    name, make = SOURCES[module]
    p, made = life_of(), make()
    if type(made) is TimeHistory:
        made = TransientSpecification(made.abscissa, made.ordinate, response_dof=made.response_dof,
                                      ordinate_dim=['acceleration'], ordinate_unit=['m/s**2'])
    if module == 'mixed':
        p.add('Tones', _mixed_tones())
    p.add(name, made)
    p.append_step('Record', 'combine', 'any.combine', {}, {}, ['Flight', *reads],
                  [*(['Tones'] if module == 'mixed' else []), name])
    run(p, 'project.issue_derivation', specification=name, by='A. Person')
    return p, name


# ---- open findings --------------------------------------------------------------------------


def with_findings():
    p = life_of()
    p.add('Spec', SOURCES['random'][1]())
    p.append_step('Record', 'screen', 'any.screen', {}, {}, ['Flight'], [], quality=[
        {'record': 'Flight', 'findings': [each.as_dict() for each in (
            SpecifyFinding.of('gap', channel_name='1Z+', effect='Four samples are missing.'),
            SpecifyFinding.of('net_velocity', measured=2.0, unit='m/s', effect='It moves on.'))]}])
    p.append_step('Record', 'combine', 'any.combine', {}, {}, ['Flight'], ['Spec'])
    return p


def test_every_open_finding_is_listed_with_what_clears_it(validate):
    p = with_findings()
    before = unchanged(p)
    said = run(p, 'project.open_findings', derivation='Record')
    assert unchanged(p) == before
    wire_views(said, validate)
    rows = table(said[1])
    assert [row['Matters'] for row in rows] == ['Blocks issue', 'Needs a look']
    assert {row['Stage'] for row in rows} == {'Screen'}
    assert rows[0]['Effect'] == 'It moves on.' and 'Do step 1 again' in rows[0]['What clears it']
    assert said[0]['rows'][0]['value'] == 'No: 1 finding to settle first'
    p['Flight'].ordinate[:] *= 2.0
    stages = [row['Stage'] for row in table(run(p, 'project.open_findings',
                                                derivation='Record')[1])]
    assert stages[0] == 'Sources' and stages[-1] == 'Combine'


def test_what_a_step_found_holds_the_issue_until_a_person_accepts_it_by_name():
    p = with_findings()
    with pytest.raises(ProtocolError, match='or a person accepts the finding by this name'):
        run(p, 'project.issue_derivation', by='A. Person')
    name = table(run(p, 'project.open_findings', derivation='Record')[1])[0]['Finding']
    with pytest.raises(ProtocolError, match='person'):
        run(p, 'project.accept_derivation_finding', 'helper', finding=name, by='A. Person')
    run(p, 'project.accept_derivation_finding', finding=name, by='A. Person')
    assert run(p, 'project.open_findings', derivation='Record')[0]['rows'][0]['status'] == 'pass'
    run(p, 'project.issue_derivation', by='A. Person')
    assert run(p, 'project.open_findings', derivation='Record')[1]['rows'] == []


def test_an_object_changed_after_its_step_made_it_is_not_issued_over():
    p = life_of()
    p.add('Between', SOURCES['random'][1]())
    p.add('Spec', SOURCES['random'][1]())
    p.append_step('Record', 'reduce', 'any.reduce', {}, {}, ['Flight'], ['Between'])
    p.append_step('Record', 'combine', 'any.combine', {}, {}, ['Between'], ['Spec'])
    p['Between'].ordinate[:] *= 2.0
    with pytest.raises(ProtocolError, match='Between changed since step 1 made it'):
        run(p, 'project.issue_derivation', by='A. Person')
    assert not p['Record'].frozen


# ---- feasibility ----------------------------------------------------------------------------

BIG = {'stroke': 10.0, 'velocity': 100.0, 'force': 1e9, 'moving_mass': 50.0,
       'acceleration': 1e6}
SMALL = {'stroke': 1e-9, 'velocity': 1e-9, 'force': 1e-9, 'moving_mass': 50.0,
         'acceleration': 1e-9}


def sweep(frequency=(20.0, 40.0), amplitude=10.0, dof='1Z+'):
    return SineSweepSpecification(
        [SineTone('Sweep', 0.0, list(frequency), np.full((2, 1), amplitude), [0], [1.0])],
        [dof], ordinate_dim='acceleration', ordinate_unit='m/s**2')


def floor(low=20.0, high=2000.0, level=4.0, channels=1):
    """A flat random specification, in SI."""
    dofs = [f'{k + 1}Z+' for k in range(channels)]
    return Specification([low, high], np.full((channels, 2), level), response_dof=dofs,
                         reference_dof=dofs, ordinate_dim='acceleration**2/frequency',
                         ordinate_unit='(m/s**2)**2/Hz')


KINDS = {'random': floor, 'sine': sweep, 'shock': SOURCES['srs'][1],
         'replication': SOURCES['classical_shock'][1]}


def checked(spec, **given):
    p = Project()
    p.add('Spec', spec)
    before = unchanged(p)
    reading, peaks = run(p, FEASIBILITY, specification='Spec', **given)
    assert unchanged(p) == before, 'a check changes nothing'
    return reading, table(peaks)


@pytest.mark.parametrize('kind', KINDS)
def test_each_kind_is_held_to_every_limit(kind, validate):
    reading, peaks = checked(KINDS[kind](), **BIG)
    wire_views([reading], validate)
    assert reading['rows'][0]['value'] == 'Within every limit given'
    assert [row['Quantity'] for row in peaks] == [
        'Peak acceleration', 'Peak velocity', 'Peak travel each way', 'Peak force']
    assert {row['Verdict'] for row in peaks} == {'Within'}
    reading, peaks = checked(KINDS[kind](), **SMALL)
    assert reading['rows'][0]['status'] == 'fail'
    assert {row['Verdict'] for row in peaks} == {'Over'}
    titles = {row['label'] for row in reading['rows']}
    assert {'Peak acceleration over the limit', 'Peak velocity over the limit',
            'Peak displacement over the limit', 'Force over the rating'} <= titles


@pytest.mark.parametrize('kind', KINDS)
def test_what_has_no_limit_is_said_and_is_not_a_pass(kind):
    reading, peaks = checked(KINDS[kind]())
    assert reading['rows'][0]['value'] == 'Not all of it could be checked'
    assert reading['rows'][0]['status'] == 'warn'
    assert [row['label'] for row in reading['rows']].count('Cannot check') == 4
    assert {row['Verdict'] for row in peaks} == {'Cannot check'}
    assert peaks[-1]['Asked'] == 'Cannot check', 'a force needs the moving mass'


def test_the_peaks_are_those_the_mathematics_gives():
    from hertzforge.core.shaker import ShakerRating
    from hertzforge.core.specify_check import check_station

    w = 2.0 * np.pi * 20.0
    rating = ShakerRating(moving_mass=50.0, body_mass=100.0)
    sine = {each['quantity']: each['value']
            for each in check_station(sweep(), rating=rating).peaks}
    # the body adds half the table's motion, and none of its acceleration
    assert sine['acceleration'] == pytest.approx(10.0)
    assert sine['velocity'] == pytest.approx(1.5 * 10.0 / w, rel=1e-6)
    assert sine['displacement'] == pytest.approx(1.5 * 10.0 / w ** 2, rel=1e-6)
    assert sine['force'] == pytest.approx(500.0)
    # a flat density: the mean squares in closed form, and a peak of 4 to 6 of the rms
    low, high, level = 20.0, 2000.0, 4.0
    random = {each['quantity']: each['value'] for each in check_station(floor()).peaks}
    for quantity, square in (
            ('acceleration', level * (high - low)),
            ('velocity', level * (1 / low - 1 / high) / (2 * np.pi) ** 2),
            ('displacement', level * (low ** -3 - high ** -3) / 3 / (2 * np.pi) ** 4)):
        assert 3.0 < random[quantity] / np.sqrt(square) < 6.0, quantity
    longer = check_station(floor(), duration=3600.0).peaks[0]['value']
    assert longer > random['acceleration']


def test_a_narrowband_and_tones_ask_for_more_than_the_floor_alone():
    from hertzforge.core.mixed_mode import Narrowband
    from hertzforge.core.specify_check import check_station

    alone = [each['value'] for each in check_station(floor()).peaks[:3]]
    band = floor()
    band.narrowbands = (Narrowband(100.0, 400.0, width=10.0, sweep_to=30.0, rate=1.0),)
    swept = check_station(band)
    assert all(a > b for a, b in zip([each['value'] for each in swept.peaks[:3]], alone,
                                     strict=True))
    assert any('bound' in note for note in swept.notes)
    tones = check_station(floor(), tones=sweep())
    assert tones.peaks[0]['value'] == pytest.approx(alone[0] + 10.0)
    elsewhere = check_station(floor(), tones=sweep(dof='9X+'))
    assert elsewhere.peaks[0]['value'] == pytest.approx(alone[0])
    assert 'no level at 1Z+' in elsewhere.findings[0].effect


def test_a_pulse_no_shaker_like_this_can_play_is_said():
    reading, _peaks = checked(KINDS['shock'](), **SMALL)
    assert 'No pulse meets it' in {row['label'] for row in reading['rows']}
    assert any('without regard to the shaker' in str(row['value']) for row in reading['rows'])


def test_a_force_on_several_shakers_and_units_not_declared_cannot_be_checked():
    reading, peaks = checked(floor(channels=2), **BIG)
    assert reading['rows'][0]['value'] == 'Not all of it could be checked'
    assert [row['Verdict'] for row in peaks if row['Quantity'] == 'Peak force'] \
        == ['Cannot check'] * 2
    assert any('which an FRF from the drives says' in str(row['value'])
               for row in reading['rows'])
    raw = Specification([20.0, 2000.0], [[1.0, 1.0]], response_dof=['1Z+'])
    reading, peaks = checked(raw, **BIG)
    assert peaks == [] and reading['rows'][0]['status'] == 'warn'
    assert any('not declared' in str(row['value']) for row in reading['rows'])
    with pytest.raises(ProtocolError, match='no tones run with it'):
        p = Project()
        p.add('Shock', KINDS['shock']())
        p.add('Tones', sweep())
        run(p, FEASIBILITY, specification='Shock', tones='Tones')


def plant(gain=1.0, response='2Z+'):
    """An FRF from one drive to the control 1Z+ and one other channel."""
    from hertzforge.core.data import Frf

    f = np.arange(20.0, 2001.0, 10.0)
    return Frf(f, np.array([np.full(f.size, 10.0), np.full(f.size, 10.0 * gain)], complex),
               response_dof=['1Z+', response], reference_dof=['9Z+', '9Z+'],
               ordinate_dim='acceleration/voltage')


def test_drives_and_notches_are_read_where_an_frf_is_given():
    from hertzforge.core.data import Frf

    p = Project()
    p.add('Spec', floor(10.0, 3000.0))
    p.add('Plant', plant())
    reading, _ = run(p, FEASIBILITY, specification='Spec', frf='Plant', drive_limit=1e-3)
    assert 'Drive over the limit' in {row['label'] for row in reading['rows']}
    f = np.arange(20.0, 2001.0, 10.0)
    p.add('Across', Frf(f, np.full((1, f.size), 10.0, complex), response_dof=['2Z+'],
                        reference_dof=['1Z+'], ordinate_dim='acceleration/acceleration'))
    limit = floor(10.0, 3000.0, 1.0)
    limit.response_dof[:] = limit.reference_dof[:] = ['2Z+']
    p.add('Profile', limit)
    reading, _ = run(p, FEASIBILITY, specification='Spec', transmissibility='Across',
                     profiles='Profile')
    assert 'Limit channel over its profile' in {row['label'] for row in reading['rows']}
    p.add('Shock', KINDS['shock']())
    reading, _ = run(p, FEASIBILITY, specification='Shock', frf='Plant')
    assert any('and no other' in str(row['value']) for row in reading['rows'])


# ---- an issued specification to its module --------------------------------------------------


def configured(part):
    """{path: value} of what a seed fills."""
    return {each['path']: each['value'] for each in part['sets']}


def reads_random(filled, part, spec):
    got = sc.specification_from_random_profile(
        {'breakpoints': filled['profile.breakpoints'], 'alarm_db': filled['profile.alarm_db'],
         'abort_db': part['protective'][0]['value']}, ['1X+'])
    assert np.allclose(got.abscissa, spec.abscissa, rtol=sc.TOLERANCE)
    assert np.allclose(np.real(got.ordinate), np.real(spec.ordinate), rtol=sc.TOLERANCE)
    assert np.allclose(got.limits['warning_upper'], spec.limits['warning_upper'], rtol=1e-4)


def reads_sine(filled, part, spec):
    (tone,) = spec.tones
    rows = filled['profile.rows']
    assert [row['freq_hz'] for row in rows] == pytest.approx(list(tone.frequency))
    assert {row['quantity'] for row in rows} == {'accel_g'}
    assert [G * row['value'] for row in rows] == pytest.approx(list(tone.amplitude[:, 0]),
                                                               rel=sc.TOLERANCE)
    assert filled['test.rate'] == {'law': 'log', 'oct_per_min': pytest.approx(3.0)}


def reads_srs(filled, part, spec):
    bands = {key[len('bands.'):]: value for key, value in filled.items()
             if key.startswith('bands.')}
    assert bands['q'] == spec.q
    f, level = np.array(filled['target']['points']).T
    drawn = np.exp(np.interp(np.log(spec.abscissa), np.log(f), np.log(G * level)))
    assert np.allclose(drawn, np.real(spec.ordinate[0]), rtol=1e-5)


def reads_pulse(filled, part, spec):
    pulse = sc.classical_pulse({key[len('pulse.'):]: value for key, value in filled.items()})
    off = np.max(np.abs(pulse.at(spec.abscissa) - np.real(spec.ordinate[0])))
    assert off <= sc.PULSE_TOLERANCE * np.max(np.abs(spec.ordinate))


def reads_twr(filled, part, spec):
    (stored,) = part['imports']
    params = stored['params']
    values = np.array([float(line) for line in params['text'].split()])
    got = sc.transient_from_reference(values, params['fs_hz'], params['units'], '1Z+')
    assert np.allclose(got.ordinate, spec.ordinate, rtol=0,
                       atol=sc.TOLERANCE * np.max(np.abs(spec.ordinate)))
    assert params['fs_hz'] == pytest.approx(spec.sample_rate)


def reads_mixed(filled, part, spec):
    parts = {each['kind']: each for each in filled['parts']}
    points = parts['floor']['breakpoints']
    assert [G ** 2 * row['psd_g2_hz'] for row in points] == pytest.approx(
        list(np.real(spec.ordinate[0])), rel=sc.TOLERANCE)
    assert len(filled['parts']) == 3, 'the floor, its narrowband and the tone made with it'
    assert '0.5' in json.dumps([each for each in filled['parts'] if each['kind'] != 'floor'])


def reads_mimo(filled, part, spec):
    got = sc.specification_from_mimo_reference(
        filled['reference'], [spec.response_dof[i] for i in range(spec.num_records)
                              if spec.response_dof[i] == spec.reference_dof[i]])
    held = {(got.response_dof[i], got.reference_dof[i]): got.ordinate[i]
            for i in range(got.num_records)}
    peak = np.max(np.abs(spec.ordinate))
    for i in range(spec.num_records):
        off = held[spec.response_dof[i], spec.reference_dof[i]] - spec.ordinate[i]
        assert np.max(np.abs(off)) <= sc.TOLERANCE * peak


READS = {'random': reads_random, 'sine': reads_sine, 'srs': reads_srs,
         'classical_shock': reads_pulse, 'twr': reads_twr, 'mixed': reads_mixed,
         'mimo_random': reads_mimo}


def test_every_seed_a_module_has_is_offered_and_no_other():
    assert set(READS) == set(issue_ops.MODULES) == set(seeds.FILLS)


@pytest.mark.parametrize('module', READS)
def test_what_a_module_reads_is_what_was_issued(module, validate):
    p, name = issued_from(module)
    before = unchanged(p)
    said = run(p, f'project.issue_to_{module}', specification=name)
    assert unchanged(p) == before, 'nothing is set up or changed'
    wire_views(said, validate)
    tones = {'tones': 'Tones'} if module == 'mixed' else {}
    part = seeds.seed(p, name, module, **tones)
    READS[module](configured(part), part, p[name])
    # what the operation shows is that seed, whole
    shown = {row['Setting']: row['Value'] for row in table(said[1])}
    assert {path: json.loads(shown[path]) for path in configured(part)} \
        == json.loads(json.dumps(configured(part)))
    assert len(table(said[2])) == len(part['protective'])
    # the revision and the hash of the record go with it
    record = p['Record']
    assert part['origin']['issued'] == {'environment': 'Life', 'revision': 'A',
                                        'record': 'Record', 'record_sha256': record.sha256}
    assert any('revision A by A. Person' in note and record.sha256 in note
               for note in part['notes'])
    assert any(record.sha256 in str(row['value']) for row in said[0]['rows'])


@pytest.mark.parametrize('module', READS)
def test_what_is_not_issued_or_not_as_issued_goes_to_no_module(module):
    p, name = issued_from(module)
    obj = p[name]
    p.add('Loose', copy.deepcopy(obj))
    with pytest.raises(ProtocolError, match='not issued'):
        run(p, f'project.issue_to_{module}', specification='Loose')
    if module == 'sine':
        obj.tones[0].amplitude[:] *= 2.0
    else:
        obj.ordinate[:] *= 2.0
    with pytest.raises(ProtocolError, match='not as revision A issued it: changed since'):
        run(p, f'project.issue_to_{module}', specification=name)


def test_the_tones_a_floor_goes_with_are_its_own_and_not_another_issues():
    p, name = issued_from('mixed')
    # another event's sine, issued into the same environment, is in the same group
    run(p, 'project.add_environment_event', event='Sweep', kind='random', duration_s=1.0)
    run(p, 'project.add_environment_source', event='Sweep', source='Flight', source_class='field')
    run(p, 'project.start_derivation', event='Sweep', name='Other')
    p.add('Other Tones', sweep())
    p.append_step('Other', 'combine', 'any', {}, {}, ['Flight'], ['Other Tones'])
    run(p, 'project.issue_derivation', derivation='Other', by='A. Person')
    assert seeds.tones_with(p, name) == 'Tones'
    (offer,) = [each for each in seeds.offers(p, 'mixed') if each['name'] == name]
    assert offer['tones'] == 'Tones'
    p['Tones'].tones[0].amplitude[:] *= 2.0
    assert seeds.tones_with(p, name) is None, 'not as the derivation made them'
    said = run(p, 'project.issue_to_mixed', specification=name)[0]['rows']
    assert any('this is the random alone' in str(row['value']) for row in said)


def test_an_agent_may_look_and_may_not_issue():
    for op in issue_ops.OPERATIONS:
        assert agent_levels.OPERATIONS[op.id] == agent_levels.PLAN
        assert not op.edits
    assert agent_levels.OPERATIONS['project.issue_derivation'] == agent_levels.PERSON_ONLY
    p, name = issued_from('random')
    run(p, 'project.issue_to_random', 'helper', specification=name)


# ---- what an environment will issue ---------------------------------------------------------


def planned(p):
    coming, issued = run(p, 'project.plan_specifications')
    return {row['Event']: row for row in table(coming)}, table(issued)


@pytest.mark.parametrize(('kind', 'module'), [
    ('random', 'random'), ('random_and_tones', 'mixed'), ('shock', 'srs'),
    ('replication', 'classical_shock')])
def test_the_plan_says_where_each_event_stands(kind, module):
    p = life_of(kind)
    assert planned(p)[0]['Event']['Status'] == 'Revision A in work in Record'
    assert planned(p)[0]['Event']['Needs'] == 'derive it in Record'
    p.add('Spec', SOURCES[module][1]())
    p.append_step('Record', 'combine', 'any', {}, {}, ['Flight'], ['Spec'])
    assert planned(p)[0]['Event']['Needs'] == 'issue Record'
    held = p['Flight'].ordinate.copy()
    p['Flight'].ordinate[:] *= 2.0
    assert planned(p)[0]['Event']['Needs'].startswith('settle 2 findings in Record')
    p['Flight'].ordinate[:] = held
    run(p, 'project.issue_derivation', by='A. Person')
    row = planned(p)[0]['Event']
    assert (row['Status'], row['Needs']) == ('Spec issued as revision A', '')


def test_a_superseded_revision_is_shown_as_such_and_said_in_a_seed():
    p, name = issued_from('random')
    run(p, 'project.start_derivation', event='Event', revises='Record', name='Next')
    assert 'Revision B in work in Next' in planned(p)[0]['Event']['Status']
    p.add('Second', SOURCES['random'][1]())
    p.append_step('Next', 'combine', 'any', {}, {}, ['Flight'], ['Second'])
    run(p, 'project.issue_derivation', derivation='Next', by='A. Person')
    assert [row['Now'] for row in planned(p)[1]] == ['Superseded by revision B', 'As issued']
    said = run(p, 'project.issue_to_random', specification=name)[0]['rows']
    assert any(row['value'] == 'Superseded by revision B' and row['status'] == 'warn'
               for row in said)
    p[name].ordinate[:] *= 2.0
    assert planned(p)[1][0]['Now'] == 'Superseded by revision B; Changed since'


def test_an_event_specified_by_another_kind_of_object_is_said():
    p = life_of('shock')
    run(p, 'project.add_environment_event', event='Empty', kind='replication', duration_s=1.0)
    p.add('Spec', SOURCES['random'][1]())
    p.append_step('Record', 'combine', 'any', {}, {}, ['Flight'], ['Spec'])
    run(p, 'project.issue_derivation', by='A. Person')
    rows = planned(p)[0]
    assert 'Spec is a Specification' in rows['Event']['Needs']
    assert rows['Empty']['Status'] == 'Not started'
    assert rows['Empty']['Needs'] == 'it has no sources'


def test_simulated_stays_marked_on_what_is_issued():
    p = life_of(label=SIM)
    spec = SOURCES['random'][1]()
    p.add('Spec', spec)
    p.append_step('Record', 'combine', 'any', {}, {},
                  [{'name': 'Flight', 'sha256': content_hash(p['Flight']), 'label': SIM}], ['Spec'])
    run(p, 'project.issue_derivation', by='A. Person')
    assert 'it rests on simulated data' in seeds.seed(p, 'Spec', 'random')['notes']
    said = run(p, 'project.issue_to_random', specification='Spec')[0]['rows']
    assert any(row['value'] == 'It rests on simulated data' for row in said)
    p['Spec'].source = SIM
    said = run(p, FEASIBILITY, specification='Spec')[0]['rows']
    assert any(row['value'] == 'The specification rests on simulated data.' for row in said)
    honest, name = issued_from('random')
    assert not any('simulated' in note for note in seeds.seed(honest, name, 'random')['notes'])


def test_the_tones_beside_an_issued_floor_are_issued_with_it():
    """The floor and its tones are one test, so neither changes, under any name."""
    p, name = issued_from('mixed')
    assert p.issued_as('Tones') == p.issued_as(name) is not None
    with pytest.raises(ValueError, match='does not change'):
        p.check_not_issued('Tones')
    p.rename('Tones', 'Orders')
    assert p.issued_as('Orders') == p.issued_as(name)
    p.add('Other Tones', sweep())
    assert p.issued_as('Other Tones') is None
