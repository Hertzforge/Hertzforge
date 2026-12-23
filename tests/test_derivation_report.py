"""The derivation report of every kind of specification, each from a record built by hand: what the
sheet says of the specification in its own units, and that nothing a step wrote is dropped."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import (
    HARDWARE,
    Psd,
    ShockSpecification,
    Specification,
    TimeHistory,
    TransientSpecification,
)
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment
from hertzforge.core.mixed_mode import Narrowband
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.report import derivation as told

G = 9.80665
DENSITY = {'ordinate_dim': 'acceleration**2/frequency', 'ordinate_unit': 'g**2/Hz'}


def flight():
    f = np.arange(20.0, 2001.0, 5.0)
    psd = Psd(f, np.ones((1, f.size)), response_dof=['1Z+'],
              ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    psd.source = HARDWARE
    return psd


def random(narrowbands=()):
    spec = Specification([20.0, 2000.0], np.full((1, 2), 0.1 * G ** 2), response_dof=['1Z+'],
                         reference_dof=['1Z+'], **DENSITY)
    spec.narrowbands = tuple(narrowbands)
    return spec


def tones(level=2.0):
    return SineSweepSpecification(
        [SineTone('Order 1', 0.0, [20.0, 40.0], np.full((2, 1), level * G), [0], [2.0]),
         SineTone('Order 2', 0.0, [40.0, 80.0], np.full((2, 1), level * G), [1], [6.0])],
        ['1Z+'], ordinate_dim='acceleration', ordinate_unit='g')


def shock():
    return ShockSpecification.from_breakpoints([10.0, 100.0], [10.0, 100.0], '1Z+', q=25.0,
                                               per_octave=3, ordinate_unit='g')


def record_of_motion():
    t = np.arange(1000) / 1000.0
    return TransientSpecification(t, 3.0 * G * np.sin(2 * np.pi * 10.0 * t)[np.newaxis],
                                  response_dof=['1Z+'], ordinate_dim=['acceleration'],
                                  ordinate_unit=['g'])


def several():
    """Two controls that move together at a coherence of 0.25, the second leading by 90 degrees."""
    own = 0.1 * G ** 2
    return Specification(
        [20.0, 2000.0], np.array([[own, own], [own, own], [0.5j * own, 0.5j * own]]),
        response_dof=['1Z+', '2Z+', '1Z+'], reference_dof=['1Z+', '2Z+', '2Z+'], **DENSITY)


def told_of(kind, spec, params=None, beside=(), accept='', **said):
    """The sheet's text, the report's text and the sheet of `spec`, issued from a record of one
    step with `params` and whatever else it `said`."""
    p = Project('Report')
    p.add('Flight', flight())
    life = Environment('Life')
    life.add_event('Event', kind=kind, duration_s=10.0)
    life.add_source('Event', 'Flight', p['Flight'], 'field')
    p.add('Life', life)
    p.add('Record', DerivationRecord('Life', 'Event'))
    for name, obj in beside:
        p.add(name, obj)
    p.add('Spec', spec)
    params = params or {}
    p.append_step('Record', 'combine', 'someone.elses_operation', params,
                  {name: 'person' for name in params}, ['Flight'],
                  [*(name for name, _obj in beside), 'Spec'], **said)
    if accept:
        p['Record'].accept(accept, 'A. Person', 'Seen.')
    p.issue_derivation('Record', 'A. Person', specification='Spec')
    text = [b['text'] for b in told.derivation_blocks(p) if b['kind'] == 'text']
    cut = next(k for k, each in enumerate(text) if each.startswith('## Derivation of'))
    page = told.sheet(p['Record'], p['Life'], p)
    return '\n'.join(text[:cut]), '\n'.join(text[cut:]), page


def rows(page, title):
    (found,) = (each for each in page['specified']['tables'] if each['title'] == title)
    return [dict(zip(found['columns'], row, strict=True)) for row in found['rows']]


def test_a_random_specification_says_its_rms_in_its_own_units():
    sheet, _report, page = told_of('random', random())
    assert page['table']['rows'][0][2] == pytest.approx(0.1)
    assert page['table']['rows'][0][3] == 'g²/Hz'
    rms = np.sqrt(0.1 * 1980.0)
    assert f'Overall rms: 1Z+ {rms:.4g} g' in sheet


def test_a_specification_in_si_is_reported_in_si():
    spec = Specification([20.0, 2000.0], np.full((1, 2), 4.0), response_dof=['1Z+'],
                         reference_dof=['1Z+'], ordinate_dim='acceleration**2/frequency',
                         ordinate_unit='(m/s**2)**2/Hz')
    sheet, _report, page = told_of('random', spec)
    assert page['table']['rows'][0][2:4] == [pytest.approx(4.0), '(m/s²)²/Hz']
    assert f'{np.sqrt(4.0 * 1980.0):.4g} m/s²' in sheet


def test_narrowbands_are_on_the_sheet_of_the_floor_they_stand_on():
    band = Narrowband(100.0, 0.2 * G ** 2, width=20.0, name='Band 1')
    _sheet, _report, page = told_of('random', random(narrowbands=[band]))
    (row,) = rows(page, 'Narrowbands Over the Floor')
    assert (row['From (Hz)'], row['To (Hz)'], row['Unit']) == (90.0, 110.0, 'g²/Hz')
    assert row['Added'] == pytest.approx(0.2)


def test_the_tones_of_a_random_and_tones_event_are_beside_its_floor():
    sheet, _report, page = told_of('random_and_tones', random(), beside=[('Tones', tones())])
    held = rows(page, 'Tones Beside the Random')
    assert [row['Tone'] for row in held] == ['Order 1', 'Order 2']
    assert held[0]['Peak at start'] == pytest.approx(2.0) and held[0]['Unit'] == 'g'
    assert '### Tones Beside the Random' in sheet
    sheet, _report, _page = told_of('random_and_tones', random())
    assert 'The tones that go with it are not in the project' in sheet


def test_a_sine_specification_says_what_each_tone_sweeps_and_how_fast():
    _sheet, _report, page = told_of('random_and_tones', tones())
    first, second = rows(page, 'Tones')
    assert (first['Rate'], first['Lasts (s)']) == ('2 Hz/s', pytest.approx(10.0))
    assert (second['Rate'], second['Lasts (s)']) == ('6 octaves/min', pytest.approx(10.0))
    assert first['Peak at end'] == pytest.approx(2.0) and first['Unit'] == 'g'


def test_a_shock_specification_says_its_q_and_its_type():
    sheet, report, page = told_of(
        'shock', shock(), {'q': 25.0, 'per_octave': 12}, quality=[
            {'record': 'Flight', 'effective': 0.011, 'crest': 0.1}])
    assert 'Shock response spectrum at Q 25, maximax' in sheet
    assert page['table']['rows'][0][1:4] == [pytest.approx(10.0), pytest.approx(10.0), 'g']
    assert '### Shock' in report
    for said in ('Step 1, Q: `25.0`', 'Points to an octave: `12`',
                 'Effective duration Te (`Flight`): `0.011` s'):
        assert said in report, said


def test_each_shocks_two_durations_are_said_under_their_own_names():
    """As the shock operations record them: by event and channel, the whole shock Te and the
    concentrated part TE (`core.shock_environment.effective_duration`)."""
    _sheet, report, _page = told_of('shock', shock(), {'per_octave': 12}, quality=[
        {'record': 'Flight', 'durations': {
            'Flight event 1, 1Z+': {'concentrated': 0.004, 'effective': 0.011},
            'Flight event 2, 1Z+': {'concentrated': 0.005, 'effective': 0.012}}}])
    topic = report.split('### Shock')[1].split('\n#')[0]
    for said in ('Effective duration Te (`Flight event 1, 1Z+`): `0.011` s',
                 'Duration of the concentrated part TE (`Flight event 1, 1Z+`): `0.004` s',
                 'Effective duration Te (`Flight event 2, 1Z+`): `0.012` s'):
        assert said in topic, topic


def test_a_replication_reference_says_its_peaks_its_length_and_its_rate():
    sheet, report, page = told_of('replication', record_of_motion(),
                                  {'high_pass': 5.0, 'segment': [1.0, 2.0]})
    assert 'A time history of 1000 samples, 0.999 s long, 1000 samples/s' in sheet
    (row,) = rows(page, 'Peaks')
    assert row['Peak'] == pytest.approx(3.0, rel=1e-3) and row['Unit'] == 'g'
    # from rest: twice the amplitude of the velocity's own swing
    assert row['Peak velocity'] == pytest.approx(2 * 3.0 * G / (2 * np.pi * 10.0), rel=1e-2)
    assert row['Velocity unit'] == 'm/s' and row['Displacement unit'] == 'm'
    assert 'High-pass: `5.0` Hz' in report and 'Segment: `[1.0, 2.0]` s' in report


def test_a_mission_says_its_exponent_its_compression_and_the_price():
    _sheet, report, _page = told_of(
        'random', random(), {'b': 8.0, 'q': 10.0, 'test_duration': 3600.0}, quality=[
            {'record': 'Flight', 'service_duration': 360000.0, 'compression_db': 2.5,
             'price': {'frequency': 40.0, 'test': 12.0, 'service': 10.0}}])
    assert '### Mission and Damage' in report
    for said in ('Fatigue exponent b: `8.0`', 'Q: `10.0`', 'Time on test: `3600.0` s',
                 'Time in service (`Flight`): `360000.0` s',
                 'Level raised by the compression (`Flight`): `2.5` dB',
                 ('Price of the compression (`Flight`): `frequency` `40.0`; `test` `12.0`; '
                 '`service` `10.0`')):
        assert said in report, said


def test_a_reference_for_several_shakers_says_how_its_channels_move_together():
    sheet, report, page = told_of(
        'random', several(), {'cross_terms': 'measured', 'transformation': 'Rigid Body'}, quality=[
            {'record': 'Flight', 'limited': ['TX'], 'free': ['RZ'], 'validity_band': [20.0, 400.0],
             'levels': {'1Z+': 14.1}}])
    (row,) = rows(page, 'Between Channels')
    assert row['Pair'] == '1Z+, 2Z+'
    assert (row['Least coherence'], row['Most coherence']) == pytest.approx((0.25, 0.25))
    assert row['Least phase (degrees)'] == pytest.approx(90.0)
    assert 'Overall rms: 1Z+ 14.07 g, 2Z+ 14.07 g' in sheet
    assert '### Reference for Several Shakers' in report
    for said in ('Cross terms: `measured`', 'Transformation: `Rigid Body`',
                 'Limited motions (`Flight`): `["TX"]`', 'Free motions (`Flight`): `["RZ"]`',
                 'Model valid in (`Flight`): `[20.0, 400.0]` Hz'):
        assert said in report, said


def test_the_phase_on_the_sheet_is_the_lead_of_the_second_channel():
    t = np.arange(4096) / 1024.0
    turn = 2 * np.pi * 64.0 * t
    history = TimeHistory(t, np.array([np.cos(turn), np.cos(turn - np.pi / 2)]),
                          response_dof=['1Z+', '2Z+'], ordinate_dim=['acceleration'] * 2,
                          ordinate_unit=['m/s**2'] * 2)
    held = history.compute_cpsds()
    line = int(np.argmin(np.abs(held.abscissa - 64.0)))
    k = next(k for k in range(held.num_records)
             if (held.response_dof[k], held.reference_dof[k]) == ('1Z+', '2Z+'))
    spec = several()
    spec.ordinate[2] = 0.05 * G ** 2 * np.exp(1j * np.angle(held.ordinate[k, line]))
    (row,) = told._pairs(spec, {0, 1}, [2])['rows']
    assert row[3:5] == pytest.approx([-90.0, -90.0]), 'the second lags by a quarter turn'


def test_phases_either_side_of_half_a_turn_are_not_a_turn_apart():
    spec = several()
    spec.ordinate[2] = 0.05 * G ** 2 * np.exp(1j * np.radians([179.0, -179.0]))
    (row,) = told._pairs(spec, {0, 1}, [2])['rows']
    assert row[4] - row[3] == pytest.approx(2.0)


def test_an_operation_the_report_has_never_heard_of_is_told_whole():
    _sheet, report, page = told_of(
        'random', random(), {'wobble': 3.5, 'nested': {'a': [1, 2]}}, note='A note of its own.',
        references=['ISO 18431-4:2007'], presets=[{'name': 'House', 'reference': '',
                                                    'sets': {'wobble': 3.5}}],
        quality=[{'record': 'Flight', 'strange_reading': {'deep': [1.0, 2.0]},
                  'long_list': [float(k) for k in range(40)], '<b>key</b>': 1,
                  'repairs': [{'kind': 'fill', 'samples': 3, 'rule': 'spline'}]}])
    for said in ('`someone.elses_operation` read `Flight` and made `Spec`', '`A note of its own.`',
                 '`wobble`: `3.5`', '`nested`: `{"a": [1, 2]}`',
                 '`strange reading` `deep` `[1.0, 2.0]`',
                 '`long list` 40 values from 0 to 39, all in the record', '`<b>key</b>` `1`',
                 '3 samples changed, `rule` `spline`', '`ISO 18431-4:2007`',
                 "This project's own, with no published source: `House`",
                 'It is not a signature', '`project.replay_derivation`'):
        assert said in report, said
    # a setting no kind of work goes by does not call up a heading
    assert not any(f'### {topic}' in report for topic in told.TOPICS)
    assert page['specified']['said']


def test_what_a_step_found_is_told_with_who_accepted_it():
    blocks = SpecifyFinding.of('net_velocity', measured=2.0, unit='m/s', effect='It moves on.',
                               record_name='Flight')
    look = SpecifyFinding.of('gap', channel_name='1Z+', effect='Four samples are missing.',
                             record_name='Flight')
    _sheet, report, _page = told_of('random', random(), accept=blocks.name, quality=[
        {'record': 'Flight', 'findings': [blocks.as_dict(), look.as_dict()]}])
    section = report.split('### Findings')[1].split('###')[0]
    accepted, waiting = section.strip().split('\n')
    assert 'blocks issue' in accepted and 'accepted by `A. Person`' in accepted
    assert 'needs a look' in waiting and 'not accepted by anyone' in waiting
    assert f'Found and not accepted, step 1: `{look.name}`' in report
