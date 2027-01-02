"""The derivation report of every kind of specification, each from a record built by hand: what the
sheet says of the specification in its own units, and that nothing a step wrote is dropped."""

from __future__ import annotations

import base64
import csv
import hashlib
import re
import shutil
import subprocess
import time

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.data import (
    HARDWARE,
    SIM,
    Psd,
    ShockSpecification,
    Specification,
    TimeHistory,
    TransientSpecification,
)
from hertzforge.core.derivation import (
    DerivationRecord,
    named_content,
    open_findings,
    rests_on_simulated,
)
from hertzforge.core.environment import Environment
from hertzforge.core.geometry import Geometry
from hertzforge.core.mixed_mode import Narrowband
from hertzforge.core.ranges import figures
from hertzforge.core.report import Report
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.record import RecordError, _Chrome, find_chrome
from hertzforge.report import derivation as told
from hertzforge.report import one_page, points_file, render_html
from hertzforge.report.shown import in_units
from hertzforge.report.standing import margin_css, origin_banner, standing_words
from hertzforge.report.viewer import page_text, read_viewer
from hertzforge.report.views import page_blocks, page_style
from hertzforge.service.projects import _events_of
from hertzforge.units import SYSTEMS

G = 9.80665
DENSITY = {'ordinate_dim': 'acceleration**2/frequency', 'ordinate_unit': 'g**2/Hz'}


def flight(label=HARDWARE):
    f = np.arange(20.0, 2001.0, 5.0)
    psd = Psd(f, np.ones((1, f.size)), response_dof=['1Z+'],
              ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    psd.source = label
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


def issued(kind, spec, params=None, beside=(), accept='', sources=1, label=HARDWARE, name='Spec',
           by='A. Person', then=(), lines=(), **said):
    """A project with `spec` issued from a record of one step with `params` and whatever else it
    `said`, and of the steps `then` done over the specification, an operation and its params each,
    with the `lines` a person added to the sheet's list."""
    p = Project('Report')
    life = Environment('Life')
    life.add_event('Event', kind=kind, duration_s=10.0)
    flights = ['Flight', *(f'Flight {k}' for k in range(2, sources + 1))]
    for each in flights:
        p.add(each, flight(label))
        life.add_source('Event', each, p[each], 'field')
    p.add('Life', life)
    p.add('Record', DerivationRecord('Life', 'Event'))
    for each, obj in beside:
        p.add(each, obj)
    name = p.add(name, spec)
    params = params or {}
    p.append_step('Record', 'combine', 'someone.elses_operation', params,
                  {each: 'person' for each in params}, flights,
                  [*(each for each, _obj in beside), name], **said)
    for operation, given in then:
        p.append_step('Record', 'margin_duration', operation, given,
                      {each: 'person' for each in given}, [name], [name])
    if accept:
        p['Record'].accept(accept, 'A. Person', 'Seen.')
    for line in lines:
        p['Record'].add_sheet_line(line, 'A. Person')
    accept_no_check(p)
    p.issue_derivation('Record', by, specification=name)
    return p


def told_of(kind, spec, params=None, beside=(), accept='', units='m-kg-N-s (g)', **said):
    """The sheet's text and the report's as a page has them in a unit system, and the sheet of
    `spec`, issued as `issued` does."""
    p = issued(kind, spec, params, beside, accept, **said)
    text = [in_units(b['text'], SYSTEMS[units]) for b in told.derivation_blocks(p)
            if b['kind'] == 'text']
    cut = next(k for k, each in enumerate(text) if each.startswith('## Derivation of'))
    page = told.sheet(p['Record'], p['Life'], p)
    return '\n'.join(text[:cut]), '\n'.join(text[cut:]), page


def rows(page, title):
    (found,) = (each for each in page['specified']['tables'] if each['title'] == title)
    return [dict(zip(found['columns'], row, strict=True)) for row in found['rows']]


@pytest.mark.parametrize('unit', ['g', 'g**2/Hz'])
def test_a_density_named_by_the_unit_under_it_is_still_a_density(unit):
    # `Psd` names a density by its channel's unit, so a level in g is `g`: read as an
    # acceleration it was printed 9.8 times too high and as "g"
    spec = Specification([20.0, 100.0], np.full((1, 2), 0.04 * G ** 2), ['1Z+'], ['1Z+'],
                         ordinate_dim='acceleration**2/frequency', ordinate_unit=unit)
    row = told._table(spec, None, 10)['rows'][0]
    assert row[2] == pytest.approx(0.04) and row[3] == 'g²/Hz'
    said, _tables = told._density(spec, None)
    assert said == [f'Overall rms: 1Z+ {(0.04 * 80.0)**0.5:.4g} g']


def test_a_random_specification_says_its_rms_in_g_where_the_project_is_in_g():
    sheet, _report, page = told_of('random', random())
    assert page['table']['rows'][0][2] == pytest.approx(0.1)
    assert page['table']['rows'][0][3] == 'g²/Hz'
    rms = np.sqrt(0.1 * 1980.0)
    assert f'Overall rms: 1Z+ {rms:.4g} g' in sheet


def test_a_specification_in_si_is_reported_in_si_in_a_project_in_si():
    spec = Specification([20.0, 2000.0], np.full((1, 2), 4.0), response_dof=['1Z+'],
                         reference_dof=['1Z+'], ordinate_dim='acceleration**2/frequency',
                         ordinate_unit='(m/s**2)**2/Hz')
    sheet, _report, page = told_of('random', spec, units='m-kg-N-s')
    assert page['table']['rows'][0][2:4] == [pytest.approx(4.0), '(m/s²)²/Hz']
    assert f'{np.sqrt(4.0 * 1980.0):.4g} m/s²' in sheet and '(m/s²)²/Hz' in sheet
    sheet, _report, _page = told_of('random', spec)
    assert f'{np.sqrt(4.0 * 1980.0) / G:.4g} g' in sheet and 'm/s²' not in sheet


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
    for said in ('| Q | 25 |', '| Points to an octave | 12 |', 'effective duration Te 0.011 s'):
        assert said in report, said


def test_each_shocks_two_durations_are_said_under_their_own_names():
    """As the shock operations record them: by event and channel, the whole shock Te and the
    concentrated part TE (`core.shock_environment.effective_duration`)."""
    _sheet, report, _page = told_of('shock', shock(), {'per_octave': 12}, quality=[
        {'record': 'Flight', 'durations': {
            'Flight event 1, 1Z+': {'concentrated': 0.004, 'effective': 0.011},
            'Flight event 2, 1Z+': {'concentrated': 0.005, 'effective': 0.012}}}])
    topic = report.split('#### Durations of the shocks, Step 1')[1].split('\n#')[0]
    for said in ('| Of | Duration of the concentrated part TE (s) | Effective duration Te (s) |',
                 '| `Flight event 1, 1Z+` | 0.004 | 0.011 |',
                 '| `Flight event 2, 1Z+` | 0.005 | 0.012 |'):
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
    assert '| High-pass | 5 Hz |' in report and '| Segment | 1 to 2 s |' in report


def test_a_mission_says_its_exponent_its_compression_and_the_price():
    _sheet, report, _page = told_of(
        'random', random(), {'b': 8.0, 'q': 10.0, 'test_duration': 3600.0}, quality=[
            {'record': 'Flight', 'service_duration': 360000.0, 'compression_db': 2.5,
             'price': {'frequency': 40.0, 'test': 12.0, 'service': 10.0}}])
    for said in ('| Fatigue exponent b | 8 |', '| Q | 10 |', '| Time on test | 3600 s |',
                 'time in service 360000 s', 'level raised by the compression 2.5 dB',
                 'price of the compression (frequency 40, test 12, service 10)'):
        assert said in report, said


def test_a_reference_for_several_shakers_says_how_its_channels_move_together():
    sheet, report, page = told_of(
        'random', several(), {'cross_terms': 'measured', 'transformation': 'Rigid Body'}, quality=[
            {'record': 'Flight', 'limited': ['TX'], 'free': ['RZ'], 'validity_band': [20.0, 400.0],
             'levels': {'1Z+': 14.1}}])
    (row,) = rows(page, 'Between Channels')
    assert row['Pair'] == '1Z+, 2Z+'
    assert (row['Least coherence'], row['Most coherence']) == pytest.approx((0.25, 0.25))
    assert row['Phase (degrees)'] == pytest.approx(90.0)
    assert row['Give or take (degrees)'] == pytest.approx(0.0, abs=1e-6)
    assert 'Overall rms: 1Z+ 14.07 g, 2Z+ 14.07 g' in sheet
    for said in ('| Cross terms | `measured` |', '| Transformation | `Rigid Body` |',
                 'limited motions `TX`; free motions `RZ`; model valid in 20 to 400 Hz'):
        assert said in report, said


def test_a_phase_that_goes_round_is_not_said_as_one_number():
    spec = several()
    turning = Specification(
        np.linspace(20.0, 2000.0, 9), np.array([
            np.full(9, spec.ordinate[0][0]), np.full(9, spec.ordinate[1][0]),
            0.5 * abs(spec.ordinate[0][0]) * np.exp(1j * np.linspace(-3.0, 3.0, 9))]),
        response_dof=['1Z+', '2Z+', '1Z+'], reference_dof=['1Z+', '2Z+', '2Z+'], **DENSITY)
    _sheet, report, page = told_of('random', turning, {'cross_terms': 'measured'})
    (row,) = rows(page, 'Between Channels')
    assert row['Phase (degrees)'] is None and row['Give or take (degrees)'] is None
    assert row['Most coherence'] == pytest.approx(0.25)
    assert 'changes by more than 30 degrees either way over the band' in report


def test_several_shakers_have_a_section_and_one_channel_has_none():
    _sheet, report, _page = told_of('random', several(), quality=[
        {'record': 'Flight', 'cross_terms': 'as averaged over 3 records',
         'realizable': {'words': 'Yes, at every line'}}])
    section = report.split('### Several Shakers')[1].split('###')[0]
    assert section.split('\n')[2:5] == [
        '- Coherence and phase: as averaged over 3 records (step 1)',
        '- Whether it is realizable: Yes, at every line (step 1)',
        '- Mapping: no step mapped it through a model']
    # said here and not a second time under the data
    assert report.count('at every line (') == 1 and report.count('realizable: Yes') == 1
    assert '### Several Shakers' not in told_of('random', random())[1]
    assert 'Coherence and phase: not recorded' in told_of('random', several())[1]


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
    assert row[3:5] == pytest.approx([-90.0, 0.0], abs=1e-4), 'the second lags by a quarter turn'


def test_phases_either_side_of_half_a_turn_are_not_a_turn_apart():
    spec = several()
    spec.ordinate[2] = 0.05 * G ** 2 * np.exp(1j * np.radians([179.0, -179.0]))
    (row,) = told._pairs(spec, {0, 1}, [2])['rows']
    assert row[3:5] == pytest.approx([180.0, 1.0]), 'a degree either side of half a turn'


def test_an_operation_the_report_has_never_heard_of_is_told_whole():
    _sheet, report, page = told_of(
        'random', random(), {'wobble': 3.5, 'nested': {'a': [1, 2]}}, note='A note of its own.',
        references=['ISO 18431-4:2007'], presets=[{'name': 'House', 'reference': '',
                                                    'sets': {'wobble': 3.5}}],
        quality=[{'record': 'Flight', 'strange_reading': {'deep': [1.0, 2.0]},
                  'long_list': [float(k) for k in range(40)], '<b>key</b>': 1,
                  'repairs': [{'kind': 'fill', 'samples': 3, 'rule': 'spline'}]}])
    for said in ('`someone.elses_operation` read `Flight` and made `Spec`. A note of its own.',
                 '| Wobble | 3.5 | from `House` |', '| Nested | A 1, 2 |',
                 'strange reading (deep 1, 2)', 'long list 40 values from 0 to 39',
                 '`<b>key</b>` 1', '3 samples changed, rule `spline`', '- ISO 18431-4:2007',
                 "This project's own, with no published source: `House`",
                 'It is not a signature', 'Replay Derivation on `Record`'):
        assert said in report, said
    assert page['specified']['said']


def test_what_a_step_found_is_told_with_who_accepted_it():
    blocks = SpecifyFinding.of('net_velocity', measured=2.0, unit='m/s', effect='It moves on.',
                               record_name='Flight')
    look = SpecifyFinding.of('gap', channel_name='1Z+', effect='Four samples are missing.',
                             record_name='Flight')
    _sheet, report, _page = told_of('random', random(), accept=blocks.name, quality=[
        {'record': 'Flight', 'findings': [blocks.as_dict(), look.as_dict()]}])
    section = report.split('### Findings')[1].split('###')[0]
    accepted, waiting, unscreened, unchecked, untimed = [each for each in section.split('\n') if each]
    assert 'blocks issue' in accepted and 'accepted by `A. Person`' in accepted
    assert 'No check was made' in unchecked and 'accepted by `A. Person`' in unchecked
    assert 'needs a look' in waiting and 'not accepted by anyone' in waiting
    # said where it was found, and only counted among what the report does not cover
    assert report.count(look.name) == 1
    assert '3 findings that need a look were not accepted by anyone: see Findings.' in report
    # what the check before issue has of the event, which no step recorded
    assert 'needs a look: Cannot be screened (Flight)' in unscreened
    assert 'needs a look: No time on test is set for' in untimed


# ---- the one page ----------------------------------------------------------------------------

#: a step's parameters, of which the sheet may print none
MANY = {f'setting_{k}': k for k in range(30)}


def wide(channels, points):
    """A random specification of `channels`, each with levels of its own at `points` points."""
    names = [f'{k + 1}Z+' for k in range(channels)]
    return Specification(np.linspace(20.0, 2000.0, points),
                         np.outer(np.arange(1, channels + 1), np.full(points, 0.1 * G ** 2)),
                         response_dof=names, reference_dof=names, **DENSITY)


SOURCE = ('A Handbook of Test Levels (2026), Table 1; the same margin is in A Second Handbook '
          '(2014), 3.12, for a vehicle of which one is made, and is held there to a floor of its '
          'own')
LONG_NAME = 'Flight 1 Screened PSDs Limit Profile with Margin'


def short(margin=(), name='Spec'):
    """Five points with a tolerance and an abort limit each way, and a margin of a long source."""
    level = 0.1 * G ** 2 * np.array([[1.0, 0.36, 3.0, 0.4, 0.4]])
    spec = Specification(
        [20.0, 56.0, 164.0, 468.0, 800.0], level, response_dof=['1Z+'], reference_dof=['1Z+'],
        **{f'{kind}_{side}': level * 10 ** (sign * db / 10) for kind, db in (
            ('warning', 3.0), ('abort', 6.0)) for side, sign in (('lower', -1), ('upper', 1))},
        **DENSITY)
    return issued('random', spec, {**MANY, 'margin_db': 3.0}, name=name, presets=[
        {'name': 'house', 'reference': SOURCE, 'sets': {'margin_db': 3.0}}, *margin])


def matrix(channels, points, fill=''):
    """A level a channel and a cross term a pair, with both limits."""
    f = np.linspace(20.0, 2000.0, points)
    names = [f'{k + 1}Z+' for k in range(channels)]
    level = [0.02 * (k + 1) * G ** 2 * (1.5 + np.sin(f / 300.0 + k)) for k in range(channels)]
    pairs = [(i, j) for i in range(channels) for j in range(i, channels)]
    held = np.array([level[i] + 0j if i == j else
                     0.3 * np.exp(0.3j * (j - i)) * np.sqrt(level[i] * level[j])
                     for i, j in pairs])
    return Specification(
        f, held, response_dof=[names[i] for i, _j in pairs],
        reference_dof=[names[j] for _i, j in pairs],
        **{f'{kind}_{side}': np.abs(held) * 10 ** (sign * db / 10) for kind, db in (
            ('warning', 3.0), ('abort', 6.0)) for side, sign in (('lower', -1), ('upper', 1))},
        **DENSITY)


def mapped(controls=6):
    """A field mapped to six controls: the operation's settings, fill and findings."""
    return issued('random', matrix(controls, 60), {**MANY, 'spread_db': 3.0}, sources=2, quality=[
        {'record': 'Flight', 'cross_terms': 'from the field pushed through the model, '
                                            'then made positive semi-definite'}])



#: settings the sheet says the origin of, each chosen by a person nothing named
CHOSEN = {**MANY, 'statistic': 'tolerance', 'coverage': 0.95, 'confidence': 0.5, 'margin_db': 3.0,
          'test_duration': 120.0}

#: every kind, and each at the size that leaves no room
SHEETS = {
    'random': lambda: issued('random', random(), MANY),
    'random with limits': short,
    'random of long texts': lambda: short(name=LONG_NAME, margin=[
        {'name': f'house {k}', 'reference': f'{SOURCE}. ' * 4, 'sets': {'coverage': 0.9}}
        for k in range(3)]),
    'random of long names': lambda: issued('random', random(), {'statistic': 'word ' * 90},
                                           name='Long ' * 80, by='A. Person ' * 40),
    'random of many points': lambda: issued('random', wide(2, 10), MANY),
    'random of more points than a page': lambda: issued('random', wide(12, 40), MANY, sources=30),
    **{f'random of {n} controls, chosen by a person not named':
       lambda n=n: issued('random', wide(n, 40), CHOSEN, sources=30) for n in (1, 6, 12)},
    'shock': lambda: issued('shock', shock(), MANY),
    'tones': lambda: issued('random_and_tones', random(), MANY, beside=[('Tones', tones())]),
    'tones alone': lambda: issued('random_and_tones', tones(), MANY),
    'several shakers': lambda: issued('random', several(), MANY),
    'several shakers at a limit': lambda: issued(
        'random', several(), {**MANY, **COVERED, 'method': 'limit_rebuild'}, name=LONG_NAME,
        presets=[{'name': 'Limit rebuild', 'reference': SOURCE, 'sets': {'coverage': 0.95}}]),
    **{f'{n} controls of {points} points{" and uneven limits" * bool(ends)}':
       lambda n=n, points=points, ends=ends: issued('random', even(n, points, ends), MANY)
       for n, ends, most in ((1, 0.0, 90), (1, 1.0, 36), (2, 0.0, 32), (4, 0.0, 16), (2, 1.0, 6))
       for points in (most, most + 1)},
    **{f'{n} controls': lambda n=n: issued('random', matrix(n, 3), MANY) for n in (2, 6, 7, 12, 24)},
    '12 controls of many lines': lambda: issued('random', matrix(12, 300), MANY),
    'a field mapped to 6 controls': mapped,
    'replication': lambda: issued('replication', record_of_motion(), MANY),
}


def pages(pdf):
    return len(re.findall(rb'/Type\s*/Page\b(?!s)', pdf))


@pytest.mark.parametrize(('kind', 'marking'), [
    *((kind, '') for kind in SHEETS),
    # a marking takes room at head and foot, which the fullest sheets have the least of
    ('1 controls of 90 points', 'MARKED'), ('12 controls', 'MARKED')])
def test_the_specification_sheet_is_the_printed_pages_it_says(kind, marking, tmp_path):
    """One, or as many as its first page declares where several controls have more plots than it
    holds: printed between a page before and a page after, it makes the report two pages longer."""
    try:
        chrome = find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    project = SHEETS[kind]()
    blocks = told.derivation_blocks(project)
    after = next(k for k, block in enumerate(blocks)
                 if block.get('text', '').startswith('## Derivation of'))
    more = sum(bool(block.get('new_page')) for block in blocks[1:after])
    assert more == {'24 controls': 2, 'random of 12 controls, chosen by a person not named': 1
                    }.get(kind, 0)
    project.add('Printed', Report('Before', [
        {'kind': 'text', 'text': 'Before.'}, *blocks[:after],
        {'kind': 'text', 'text': 'After.', 'new_page': True}], marking=marking))
    exported = project.export_report_pdf('Printed', str(tmp_path / 'sheet.pdf'))
    with open(exported, 'rb') as file:
        assert pages(file.read()) == 3 + more, 'as it is exported'
    # and the page the report is drawn on by itself, which has taller rows and figures
    (tmp_path / 'page.html').write_text(render_html(project['Printed'], project),
                                        encoding='utf-8')
    browser = _Chrome(chrome, 1000, 1000)
    try:
        browser.call('Page.enable')
        browser.call('Page.navigate', {'url': (tmp_path / 'page.html').as_uri()})
        deadline = time.monotonic() + 30
        while not browser.evaluate("document.readyState === 'complete'"
                                   " && document.body.innerText.includes('After.')"):
            assert time.monotonic() < deadline, 'the page did not draw'
            time.sleep(0.05)
        printed = browser.call('Page.printToPDF', {'preferCSSPageSize': True})
    finally:
        browser.close()
    assert pages(base64.b64decode(printed['data'])) == 3 + more, 'as the page itself prints'


#: where the blocks of a page are and how high, once each of its plots is drawn
LAID = """(() => { const r = [...document.querySelectorAll('section')]
    .map(each => each.getBoundingClientRect());
  const wide = [...document.querySelectorAll('.tablewrap')]
    .every(each => each.scrollWidth <= each.clientWidth + 1);
  return document.querySelectorAll('canvas').length >= PLOTS && r.length >= BLOCKS
    ? [r.at(-1).bottom - r[0].top, wide] : null })()"""


#: the space between the texts of each two cells beside each other, in every table of a page
GAPS = """(() => { const rows = [...document.querySelectorAll('.tight tr')];
  const text = cell => { const r = document.createRange(); r.selectNodeContents(cell);
    return r.getBoundingClientRect(); };
  return rows.length ? rows.flatMap(row => [...row.cells].slice(1).filter(
      (cell, k) => cell.textContent && row.cells[k].textContent).map(
      cell => text(cell).left - text(cell.previousElementSibling).right)) : null })()"""


def points(count, limits):
    """One channel of `count` points, whose levels take as many figures as any do."""
    level = np.linspace(0.0012345, 0.0045678, count)[None] * G ** 2
    return issued('random', Specification(
        np.geomspace(20.0, 2000.0, count), level, response_dof=['1Z+'], reference_dof=['1Z+'],
        **{f'{kind}_{side}': level * by for kind, side, by in (
            ('warning', 'lower', 0.5), ('warning', 'upper', 2.0), ('abort', 'lower', 0.25),
            ('abort', 'upper', 4.0)) if limits}, **DENSITY), MANY)


#: one channel's points, whether it has limits, whether the table leaves those to the tolerance
#: said over it, and the columns the points are set in. A plot is beside every one
POINTS = [(13, False, False, 2), (13, True, False, 2), (14, False, False, 2), (14, True, False, 2),
          (20, False, False, 2), (20, True, False, 2), (26, False, False, 3), (26, True, False, 2),
          (40, False, False, 3), (40, True, True, 3), (60, False, False, 4), (60, True, True, 4)]


@pytest.mark.parametrize(('count', 'limits', 'said', 'across'), POINTS)
def test_a_longer_table_is_set_in_columns_so_the_plot_stays(count, limits, said, across):
    """Each point once and in order down the columns, with the plot over them."""
    project = points(count, limits)
    sheet = sheet_of(project)
    assert [block['kind'] for block in sheet] == ['text', 'plot', 'text']
    assert 'In the derivation report: its plot' not in sheet[0]['text']
    assert ('The limits of each point: they are the tolerance above' in sheet[0]['text']) == said
    note, _blank, heads, _edge, *lines = in_units(sheet[-1]['text'], SYSTEMS[
        'm-kg-N-s (g)']).splitlines()
    assert note == '`1Z+`, every level in g²/Hz'
    assert heads.count('Frequency (Hz)') == across
    cells = [[cell.strip() for cell in line.strip('|').split('|')] for line in lines]
    wide = (6 if limits and not said else 2) + 1
    spec = project['Spec']
    found = [row[k * wide:(k + 1) * wide - 1] for k in range(across) for row in cells
             if row[k * wide]]
    assert [each[:2] for each in found] == [
        [f'{f:.4g}', figures(level / G ** 2)]
        for f, level in zip(spec.abscissa, np.real(spec.ordinate[0]), strict=True)]
    assert all(all(each) for each in found)


@pytest.mark.parametrize('kind', [
    'random', 'random with limits', 'random of long texts', 'shock', 'tones', 'tones alone',
    'several shakers at a limit', '2 controls', '7 controls', '12 controls',
    '1 controls of 90 points', '1 controls of 36 points and uneven limits',
    '2 controls of 32 points', '4 controls of 17 points',
    (26, False), (40, True), (60, False), (60, True)])
def test_what_fits_on_the_sheet_is_what_a_browser_lays_out(kind, tmp_path):
    """The heights `report.one_page` adds up are never less than those drawn, on either page, and
    no more than three lines over."""
    try:
        chrome = find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    project = SHEETS[kind]() if isinstance(kind, str) else points(*kind)
    (_name, record), = told._issued_in(project)
    (held, page, _of, _record), = told._read([('Record', record)], project)
    laid, blocks = told._laid_out(page), told.sheet_blocks(page)
    # the first page: the plots it has no room for are on pages of their own
    blocks = blocks[:next((k for k, each in enumerate(blocks) if k and each.get('new_page')), None)]
    project.add('Printed', Report('Before', blocks))
    drawn = project._viewer_export('Printed'), render_html(project['Printed'], project)
    script = LAID.replace('PLOTS', str(len(laid['plots']))).replace('BLOCKS', str(len(blocks)))
    for style, html in zip(one_page.DRAWN, drawn, strict=True):
        said = one_page.height(
            style, told._title_said(held['title']), told._facts_with(page, laid),
            len(laid['plots']), told._caption_said(page, len(laid['plots'])), laid['tables'],
            laid['note'], laid['close'], laid['beside'])
        (tmp_path / 'page.html').write_text(html, encoding='utf-8')
        browser = _Chrome(chrome, 1000, 1000)
        try:
            browser.call('Emulation.setDeviceMetricsOverride', {
                'width': round(one_page.WIDTH), 'height': 1000, 'deviceScaleFactor': 1,
                'mobile': False})
            browser.call('Emulation.setEmulatedMedia', {'media': 'print'})
            browser.call('Page.enable')
            browser.call('Page.navigate', {'url': (tmp_path / 'page.html').as_uri()})
            deadline, last = time.monotonic() + 30, None
            while (now := browser.evaluate(script)) is None or now != last:
                assert time.monotonic() < deadline, 'the page did not draw'
                last = now
                time.sleep(0.4)
        finally:
            browser.close()
        high, whole = now
        assert high - 1 <= said <= high + 3 * style.line + 5
        assert whole, 'a table is wider than the page'


def test_a_name_of_two_words_is_broken_where_an_entry_needs_more_than_its_line():
    """A browser gives the names' column less than its widest name asks once an entry beside
    them runs over its line, and that name, of two words, is then set on two lines. The sheet
    for tones has such a name (`Tone tolerance`), and was a line taller than it was said to be."""
    names = [('Environment', 'Life'), ('Tone tolerance', 'not stated'), ('Issued', 'Revision A')]
    for style in one_page.DRAWN:
        alone = one_page._facts(style, names)
        wide = 'a tone beside a floor, and what each of them is worth ' * 6
        room = one_page.WIDTH - min(one_page._across('Tone tolerance', style.size),
                                    one_page._NAMES) - 2 * style.pad
        more = one_page.lines(wide, style.size, room) - 1
        pressed = one_page._facts(style, [*names, ('Specified as', wide)])
        # the long entry's own row and lines, and one line more for the name that is broken
        broken = one_page.lines('Tone tolerance', style.size, one_page._NAMES) == 1
        assert more >= 1
        assert pressed == pytest.approx(alone + style.row + style.line * (more + broken))


@pytest.mark.parametrize('controls', [1, 6, 12])
def test_the_columns_of_the_sheet_have_a_gap_between_them(controls, tmp_path):
    """On the page that prints: no text of a cell comes nearer the next than two letters."""
    try:
        chrome = find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    project = points(8, True) if controls == 1 else SHEETS['12 controls']() if controls == 12 \
        else issued('random', matrix(6, 3), MANY)
    project.add('Printed', Report('Before', sheet_of(project)))
    (tmp_path / 'page.html').write_text(project._viewer_export('Printed'), encoding='utf-8')
    browser = _Chrome(chrome, 1000, 1000)
    try:
        browser.call('Page.enable')
        browser.call('Page.navigate', {'url': (tmp_path / 'page.html').as_uri()})
        deadline = time.monotonic() + 30
        while (gaps := browser.evaluate(GAPS)) is None:
            assert time.monotonic() < deadline, 'the page did not draw'
            time.sleep(0.2)
    finally:
        browser.close()
    assert gaps and min(gaps) >= 8


def test_a_sheet_of_many_controls_draws_all_the_rows_of_plots_there_is_room_for():
    """What is left blank is less than one more row of them."""
    long = 'A name that is long and goes on ' * 7
    project = issued('random', matrix(24, 300), MANY, name=long)
    (_name, record), = told._issued_in(project)
    (held, page, _of, _record), = told._read([('Record', record)], project)
    laid = told._laid_out(page)
    count, beside = len(laid['plots']), laid['beside']
    assert (count, beside) == (8, 4)
    more = {**laid, 'plots': [*laid['plots'], *laid['plots_left'][:beside]],
            'plots_left': laid['plots_left'][beside:]}
    assert not one_page.fits(told._title_said(held['title']), told._facts_with(page, more),
                             count + beside, told._caption_said(page, count + beside), [], '',
                             False, beside)


@pytest.mark.parametrize('points', [2, 3, 40])
@pytest.mark.parametrize('channels', [8, 9, 12])
def test_a_sheet_draws_every_channel_where_the_plots_can_be_read(channels, points):
    sheet = sheet_of(issued('random', matrix(channels, points), MANY))
    assert [each['label'] for each in sheet[1]['panels']] == [
        f'{k}Z+' for k in range(1, channels + 1)]
    assert ' of ' not in sheet[1]['caption'].split('channels')[0]
    # beside each other three, or four where three take a line more than there is room for
    assert sheet[1].get('across', 3) in (3, 4)


def test_a_plot_on_the_sheet_is_no_narrower_than_one_that_can_be_read():
    least, _high = one_page.LEAST_PLOT
    for count in range(1, 31):
        for beside in one_page.grids(count):
            wide = (one_page.WIDTH - (beside - 1) * one_page.BETWEEN_PLOTS) / beside
            assert wide >= least
    assert list(one_page.grids(12)) == [3, 4] and list(one_page.grids(2)) == [2]


def test_a_report_that_ends_on_a_page_has_no_blank_one_after_it(tmp_path):
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    project = Project('One')
    project.add('Printed', Report('One', [{'kind': 'text', 'text': 'All of it.'}]))
    with open(project.export_report_pdf('Printed', str(tmp_path / 'one.pdf')), 'rb') as file:
        assert pages(file.read()) == 1


def said_on_each_page(pdf):
    """The words of each page of a PDF."""
    if shutil.which('pdftotext') is None:
        pytest.skip('pdftotext is not here')
    words = subprocess.run(['pdftotext', '-layout', str(pdf), '-'], check=True,
                           capture_output=True, text=True).stdout
    return words.split('\f')[:-1]


@pytest.mark.parametrize('marking', ['', 'MARKED'])
@pytest.mark.parametrize('identity', [False, True])
def test_every_printed_page_says_how_the_derivation_stands(marking, identity, tmp_path):
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    project = issued('random', random(), MANY, label=SIM)
    project.add('Printed', Report('Before', [
        {'kind': 'text', 'text': 'Before.'}, *told.derivation_blocks(project),
        {'kind': 'text', 'text': 'After.', 'new_page': True}], marking=marking,
        **({'features': ['report_identity']} if identity else {})))
    out = tmp_path / 'report.pdf'
    project.export_report_pdf('Printed', str(out))
    every = said_on_each_page(out)
    assert len(every) >= 4
    for page in every:
        assert page.count('Revision A. In it: simulated data') == 1
        assert page.count('MARKED') == (2 if marking else 0)


def test_a_report_of_no_derivation_and_no_marking_is_styled_as_before():
    plain = Report('Plain', [{'kind': 'text', 'text': 'Words.'}], marking='')
    assert margin_css(plain) == '' and page_style(plain, {}) == ''
    two = Report('Two', [{'kind': 'text', 'text': '', 'standing': {
        'of': name, 'revision': 'A', 'marks': marks}} for name, marks in (
            ('One', []), ('Other', ['model predictions']))])
    assert standing_words(two) == ('2 specifications. In one or more of them: '
                                   'model predictions')


@pytest.mark.parametrize('kind', SHEETS)
def test_the_sheet_prints_no_steps_parameters_and_points_to_the_report(kind):
    project = SHEETS[kind]()
    blocks = told.derivation_blocks(project)
    after = next(k for k, block in enumerate(blocks)
                 if block.get('text', '').startswith('## Derivation of'))
    sheet = '\n'.join(block.get('text', '') for block in blocks[:after])
    assert 'setting_' not in sheet and 'Step 1' not in sheet
    assert 'See the derivation report' in sheet
    assert f'Its record begins `{project["Record"].seal[:12]}`' in sheet
    assert '`Life`, event `Event`' in sheet and 'Revision A' in sheet
    more = [b['text'] for b in blocks[1:after] if b.get('new_page')]
    assert blocks[0]['new_page'] and all(
        each.endswith(f', Page {k} of {len(more) + 1}') for k, each in enumerate(more, 2))
    assert bool(more) == ('of this sheet: the plot' in sheet)
    # the table or the plot, whatever its size
    assert any(b['kind'] == 'plot' for b in blocks[:after]) \
        or '| Channel |' in sheet or '| Frequency (Hz) |' in sheet
    # nothing left out of the page is left unsaid
    # (with the numbers as wide as the report leaves room for)
    page = told.sheet(project['Record'], project['Life'], project, told.AS_SHOWN)
    assert ('| Channel | Frequency' in sheet or '| Frequency (Hz) |' in sheet or 'the table of its points, ' in sheet) == bool(page['table']['rows'])
    assert page['table']['why'] in sheet
    for each in page['specified']['tables']:
        assert each['title'] in sheet


def sheet_of(project):
    """The sheet's blocks alone."""
    blocks = told.derivation_blocks(project)
    return blocks[:next(k for k, block in enumerate(blocks)
                        if block.get('text', '').startswith('## Derivation of'))]


@pytest.mark.parametrize('kind', ['several shakers', '7 controls', '24 controls'])
def test_a_known_difference_is_one_entry_however_many_controls_and_pages(kind, monkeypatch):
    monkeypatch.setattr(told.kinds, 'known_differences', lambda *_: [
        "The model's closing check was not current. Run it again to have one."])
    sheet = '\n'.join(block.get('text', '') for block in sheet_of(SHEETS[kind]()))
    assert sheet.count('Known differences') == 1
    assert sheet.count("The model's closing check was not current.") == 1


def test_a_short_specifications_sheet_has_its_table_and_its_plot():
    """And on the plot the tolerance and the abort limits differ by their dash."""
    project = short(name=LONG_NAME)
    sheet = sheet_of(project)
    assert [block['kind'] for block in sheet] == ['text', 'plot', 'text']
    assert sheet[2]['text'].startswith('`1Z+`, every level in ')
    assert '| Channel |' not in sheet[2]['text'] and 'Not here' not in sheet[0]['text']
    (view,) = next(block['views'] for block in page_blocks(Report('One', sheet), project)
                   if block['kind'] == 'figure')
    assert (view['x']['scale'], view['y']['scale']) == ('log', 'log')
    dashes = {series['name']: series.get('dash_name') for series in view['series']}
    assert {name: dash for name, dash in dashes.items() if dash} == {
        'Alarm, lower': 'dashed', 'Alarm, upper': 'dashed',
        'Abort, lower': 'dotted', 'Abort, upper': 'dotted'}
    lines = {series['name']: series['y'] for series in view['series']}
    assert np.allclose(lines['Abort, upper'] / lines['Alarm, upper'], 10 ** 0.3, rtol=1e-3)


@pytest.mark.parametrize('written', ['(m/s**2)**2/Hz', 'm/s**2', 'g**2/Hz'])
@pytest.mark.parametrize(('system', 'unit', 'level'), [
    ('m-kg-N-s', '(m/s²)²/Hz', 0.1 * G ** 2), ('in-slinch-lbf-s (g)', 'g²/Hz', 0.1)])
def test_the_plot_and_the_table_of_a_sheet_are_in_the_same_units(written, system, unit, level):
    """Those the project is shown in, whatever units the specification was written in."""
    spec = random()
    spec.ordinate_unit[:] = [written] * len(spec.ordinate_unit)
    project = issued('random', spec)
    page = page_blocks(Report('One', sheet_of(project)), project, SYSTEMS[system])
    assert f'every level in {unit}</p>' in page[-1]['html'] and f'>{figures(level)}<' in page[-1]['html']
    (view,) = next(block['views'] for block in page if block['kind'] == 'figure')
    assert view['y']['unit'] == unit
    assert np.allclose(view['series'][0]['y'], level, rtol=1e-3)


def test_a_sheet_with_no_room_for_its_table_says_so():
    """Channels are plotted before their points are listed, and the page says where those are,
    and there they are."""
    project = issued('random', wide(9, 12), MANY)
    sheet = sheet_of(project)
    # the last is the lines to sign, which are of the sheet whatever it has no room for
    assert [block['kind'] for block in sheet] == ['text', 'plot', 'text']
    assert sheet[-1]['sign'] and not sheet[-1]['text']
    assert [each['label'] for each in sheet[1]['panels']] == [f'{k}Z+' for k in range(1, 10)]
    assert 'In the derivation report: the table of its points, 108 rows.' in sheet[0]['text']
    assert len(listed(project)) == 108


def even(channels, points, ends=0.0):
    """Channels of `points` breakpoints with alarm and abort limits, `ends` dB wider at the last
    point than at the first."""
    f = np.geomspace(20.0, 2000.0, points)
    level = np.array([(k + 1) * 0.02 * G ** 2 * (1.5 + np.sin(f / 300.0 + k))
                      for k in range(channels)])
    names = [f'{k + 1}Z+' for k in range(channels)]
    return Specification(f, level, response_dof=names, reference_dof=names, **{
        f'{kind}_{side}': level * 10 ** (sign * (db + np.linspace(0.0, ends, points)) / 10)
        for kind, db in (('warning', 3.0), ('abort', 6.0))
        for side, sign in (('lower', -1), ('upper', 1))}, **DENSITY)


def listed(project):
    """The points in the derivation report's own table of them, a row each."""
    blocks = told.derivation_blocks(project)[len(sheet_of(project)):]
    found = [block['text'] for block in blocks
             if block.get('text', '').startswith('### Points of the Specification')]
    return found[0].splitlines()[4:] if found else []


#: the controls, how uneven their limits are, and the most breakpoints a sheet holds with its plot
HELD = [(1, 0.0, 90), (1, 1.0, 36), (2, 0.0, 32), (3, 0.0, 21), (4, 0.0, 16), (2, 1.0, 6)]


@pytest.mark.parametrize(('channels', 'ends', 'most'), HELD)
def test_a_sheet_keeps_its_plot_and_its_table_to_a_count_and_then_the_table_goes_on(
        channels, ends, most):
    """The table continues in the derivation report, which has every point."""
    for points, whole in ((most, True), (most + 1, False)):
        project = issued('random', even(channels, points, ends), MANY)
        sheet = sheet_of(project)
        assert [block['kind'] for block in sheet] == ['text', 'plot', 'text']
        said = re.search(r'All but the first (\d+) of its (\d+) points: the table continues in the '
                         r'derivation report\.', sheet[0]['text'])
        if whole:
            assert said is None and not listed(project)
            continue
        assert int(said[2]) == channels * points
        assert told.LEAST_POINTS <= int(said[1]) < channels * points
        rows = listed(project)
        assert len(rows) == channels * points
        # with the limits, which the sheet may have left to its tolerance
        assert all(row.count('|') == 9 for row in rows)


#: the words of every cell of each table that lists points, by its rows
POINT_TABLES = """[...document.querySelectorAll('table')].filter(
    (table) => table.innerText.includes('Frequency (Hz)')).map((table) =>
    [...table.querySelectorAll('tr')].map((row) =>
        [...row.querySelectorAll('th, td')].map((cell) => cell.textContent.trim())))"""


def points_in(lines):
    """The points in the lines of tables, each line its cells: (control, frequency, level), from
    a point to a row, or from a frequency to a row with the controls across."""
    out, across = [], None
    for cells in lines:
        if cells and re.fullmatch(r'\d+Z\+', cells[-1]):
            across = [each for each in cells if re.fullmatch(r'\d+Z\+', each)]
        elif cells and cells[0] == 'Channel':
            across = None
        elif across is None and re.fullmatch(r'\d+Z\+', cells[0] if cells else '') \
                and not cells[1].endswith(','):      # one of the levels a line of words gives
            out.append((cells[0], f'{float(cells[1]):.4g}', f'{float(cells[2]):.4g}'))
        elif across and len(cells) == len(across) + 1 and all(
                re.fullmatch(r'[\d.]+(e[+-]?\d+)?', each) for each in cells):
            out += [(name, f'{float(cells[0]):.4g}', f'{float(level):.4g}')
                    for name, level in zip(across, cells[1:], strict=True)]
    return out


@pytest.mark.parametrize(('channels', 'count', 'ends'), [(12, 12, 0.0), (12, 12, 1.0), (24, 60, 0.0)])
def test_the_report_lists_every_point_of_every_control(channels, count, ends, tmp_path):
    """Read back from the page and from its print: only the one-page sheet may leave points to
    the report."""
    try:
        chrome = find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    spec = even(channels, count, ends)
    project = issued('random', spec, MANY)
    every = {(f'{k + 1}Z+', f'{f:.4g}', f'{level / G ** 2:.4g}')
             for k in range(channels) for f, level in zip(spec.abscissa, spec.ordinate[k].real,
                                                          strict=True)}
    assert len(every) == channels * count > told.SHEET_ROWS

    project.add('Printed', Report('Whole', told.derivation_blocks(project)))
    (tmp_path / 'page.html').write_text(project._viewer_export('Printed'), encoding='utf-8')
    browser = _Chrome(chrome, 1000, 1000)
    try:
        browser.call('Page.enable')
        browser.call('Page.navigate', {'url': (tmp_path / 'page.html').as_uri()})
        deadline, last = time.monotonic() + 30, None
        while (now := browser.evaluate(POINT_TABLES)) != last or not now:
            assert time.monotonic() < deadline, 'the page did not draw'
            last = now
            time.sleep(0.4)
    finally:
        browser.close()
    listed_here = points_in(row for table in now for row in table)
    assert set(listed_here) == every and len(listed_here) == len(every)

    project.export_report_pdf('Printed', str(tmp_path / 'report.pdf'))
    printed = points_in(line.split() for page in said_on_each_page(tmp_path / 'report.pdf')
                        for line in page.splitlines())
    assert set(printed) == every and len(printed) == len(every)
    # and the sheet says where they are
    assert any('the derivation report lists them' in block.get('text', '')
               for block in sheet_of(project))


@pytest.mark.parametrize(('channels', 'points'), [(16, 3), (24, 2), (16, 40)])
def test_a_sheet_with_no_room_for_every_plot_says_which_are_elsewhere(channels, points):
    """Plots come before a table that would fit in their place."""
    project = issued('random', matrix(channels, points), MANY)
    sheet = sheet_of(project)
    shown = [each['label'] for each in sheet[1]['panels']]
    assert shown == [f'{k}Z+' for k in range(1, len(shown) + 1)] and 3 <= len(shown) < channels
    assert f'the first {len(shown)} of {channels} channels' in sheet[1]['caption']
    more = [block for block in sheet if block['kind'] == 'plot'][1:]
    assert more and [each['label'] for block in more for each in block['panels']] == [
        f'{k}Z+' for k in range(len(shown) + 1, channels + 1)]
    where = 'On page 2 of this sheet: ' if len(more) == 1 else (
        f'On pages 2 to {len(more) + 1} of this sheet: ')
    assert f'{where}the plots of ' in sheet[0]['text']
    assert [block['text'].rpartition(', ')[2] for block in sheet if block.get('new_page')][-len(
        more):] == [f'Page {k} of {len(more) + 1}' for k in range(2, len(more) + 2)]
    # and there they are: each channel once in the sheet and the report together, then every pair
    figures = [block for block in told.derivation_blocks(project) if block['kind'] == 'plot']
    assert [each['label'] for block in figures if block['mode'] == 'derived'
            for each in block['panels']] == ['1Z+']     # the one channel its source has
    levels = [each['label'] for block in figures if block['mode'] == 'curves' for each in block['panels']
              if 'component' not in each]
    assert levels == [f'{k}Z+' for k in range(1, channels + 1)]
    # of this many pairs a map of them all, those most coherent drawn, and a line to a channel
    assert sum(block['mode'] == 'coherence_map' for block in figures) == 1
    for component in ('magnitude', 'phase'):
        assert sum(each.get('component') == component for block in figures
                   for each in block.get('panels', ())) == 6
    (between,) = [block['text'] for block in told.derivation_blocks(project)
                  if block.get('text', '').startswith('### Between Channels')]
    assert f'{channels * (channels - 1) // 2} pairs of channels have a cross term' in between
    assert all(f'| `{k}Z+` | ' in between for k in range(1, channels + 1))


def test_the_lists_and_the_lines_to_sign_come_after_the_pages_of_plots():
    """The pages of plots are numbered on from the first, so nothing comes between."""
    first, *middle, last = sheet_of(issued('random', matrix(16, 3), MANY, lines=['The bay was empty.']))
    pages = [block['text'] for block in middle if block.get('new_page')]
    assert pages and pages[0].endswith(f'Page 2 of {len(pages) + 1}')
    assert 'On page 2 of this sheet: ' in first['text'] or 'On pages 2 to ' in first['text']
    assert last['new_page'] and 'The bay was empty.' in last['text']
    assert last['sign'] and not any(block.get('sign') for block in (first, *middle))
    assert '| Assumptions | 1, on a later page, which the signature covers |' in first['text']
    # with no pages of plots it is the next one
    (first, *_middle, last) = sheet_of(issued('random', random(), MANY, lines=['The bay was empty.']))
    assert '| Assumptions | 1, on the page after, which' in first['text'] and last['sign']


def test_pairs_written_as_zero_at_every_line_are_not_counted_as_cross_terms():
    """Four of 12 controls held to nothing, so with no cross term to any other: of 12 x 11 / 2 = 66
    pairs, those between the other eight, 8 x 7 / 2 = 28, have one."""
    spec = matrix(12, 3)
    held = np.array(spec.ordinate)
    for row in range(spec.num_records):
        pair = (str(spec.response_dof[row]), str(spec.reference_dof[row]))
        if pair[0] != pair[1] and {'9Z+', '10Z+', '11Z+', '12Z+'} & set(pair):
            held[row] = 0.0
    spec.ordinate = held
    project = issued('random', spec, MANY)
    sheet = sheet_of(project)
    assert ('28 of the 66 pairs of 12 channels have a cross term, the rest zero at every line'
            in sheet[0]['text'])
    (between,) = [block['text'] for block in told.derivation_blocks(project)
                  if block.get('text', '').startswith('### Between Channels')]
    assert '28 of the 66 pairs of channels have a cross term' in between
    assert 'The other 38 are zero at every line' in between


@pytest.mark.parametrize('channels', [1, 2, 4])
def test_every_channel_is_drawn_with_a_legend_that_tells_its_limits_apart(channels):
    """By dash and by word, on each of the two pages a report is drawn on."""
    project = issued('random', matrix(channels, 3), MANY)
    report = project[project.generate_report('specify', name='Report')]
    figure = next(block for block in page_blocks(report, project)
                  if block['kind'] == 'figure' and 'revision A; the level' in block['caption'])
    said = 'the level solid, alarm limits dashed, abort limits dotted'
    assert said in figure['caption'] and len(figure['views']) == channels
    assert 'drop-down' not in figure['caption']
    for view in figure['views']:
        dashes = {each['name'].split(', ')[0].split(' ')[0].lower(): each.get('dash_name')
                  for each in view['series'] if each['role'] in ('tolerance', 'abort')}
        assert dashes == {'alarm': 'dashed', 'abort': 'dotted'}
    if channels > 1:
        assert figure['panels'] == [['Level', ''], ['Alarm limits', 'dashed'],
                                    ['Abort limits', 'dotted']]


@pytest.mark.parametrize('kind', SHEETS)
def test_nothing_on_the_sheet_is_cut_short(kind):
    project = SHEETS[kind]()
    text = '\n'.join(block.get('text', '') for block in sheet_of(project))
    assert '...' not in text and '…' not in text


def test_a_long_source_of_a_margin_is_printed_whole():
    facts = dict(told.sheet((p := short())['Record'], p['Life'], p)['facts'])
    assert facts['Margin'] == f'3 dB: house, {SOURCE}'


def test_a_text_too_long_for_the_page_is_given_in_whole_statements():
    said = told._whole(f'{SOURCE}. ' * 4, 230)
    assert said == f'{SOURCE}; the rest is in the derivation report'
    assert told._whole('word ' * 90, 330) == 'in the derivation report'
    facts = dict(told.sheet((p := SHEETS['random of long names']())['Record'], p['Life'],
                            p)['facts'])
    assert 'in the derivation report' in facts['Issued'] and 'Long' not in facts['The rest']


def test_the_sheet_says_where_the_statistic_the_margin_and_the_time_came_from():
    blocks = SpecifyFinding.of('net_velocity', measured=2.0, unit='m/s', effect='It moves on.',
                               record_name='Flight')
    look = SpecifyFinding.of('gap', channel_name='1Z+', effect='Four samples are missing.',
                             record_name='Flight')
    project = issued(
        'random', random(), {'statistic': 'tolerance', 'coverage': 0.95, 'confidence': 0.5,
                             'margin_db': 0.0, 'test_duration': 120.0},
        accept=blocks.name, sources=3, presets=[
            {'name': 'P95/50', 'reference': 'NASA-STD-7001C, 4.5.2',
             'sets': {'coverage': 0.95, 'confidence': 0.5}},
            {'name': 'House', 'reference': '', 'sets': {'margin_db': 3.0}}],
        quality=[{'record': 'Flight', 'findings': [blocks.as_dict(), look.as_dict()]}])
    facts = dict(told.sheet(project['Record'], project['Life'], project)['facts'])
    assert facts['Statistic'] == 'Tolerance limit 95 / 50: P95/50, NASA-STD-7001C, 4.5.2'
    assert facts['Margin'] == "3 dB: `House`, this project's own"
    assert facts['Duration'] == ('In service 10 s each time, 1 time in the life (the event); on '
                                 'test 2 min (120 s): chosen by a person at the station, not named')
    assert facts['Sources'] == '3 field records'
    # that nothing was checked; the gap, and each of the three spectra, which have no time history to look for faults in
    assert facts['Findings'] == ('2 accepted by a person; 4 open, needs a look: named in the '
                                 'derivation report')


COVERED = {'statistic': 'tolerance', 'coverage': 0.95, 'confidence': 0.5}


def statistic_of(project):
    return dict(told.sheet(project['Record'], project['Life'], project)['facts'])['Statistic']


def test_a_matrix_says_what_its_coverage_holds_for():
    """A limit rebuild's holds at each control and each combination. Levels limited a channel at a
    time and given cross terms afterward claim no combination."""
    rebuilt = statistic_of(issued('random', several(), {**COVERED, 'method': 'limit_rebuild'}))
    assert rebuilt.startswith('Tolerance limit 95 / 50: chosen by a person')
    assert ('the coverage stated holds at each control and each linear combination of them, one at '
            'a time, and is not a statement about whole flights') in rebuilt
    filled = statistic_of(issued('random', several(), COVERED))
    assert ('holds at each control, one at a time, and not at a combination of them, and is not a '
            'statement about whole flights') in filled
    for spec, params in ((random(), COVERED), (several(), {**COVERED, 'statistic': 'envelope'})):
        assert 'flights' not in statistic_of(issued('random', spec, params))


def test_an_annex_reference_in_table_coordinates_names_no_limit():
    """Its form holds a limit's settings too, at their defaults, and the annex reads none."""
    said = statistic_of(issued('random', several(), {
        **COVERED, 'method': 'annex', 'combine_by': 'annex'}))
    assert said == "The records' weighted average, no statistic: no source recorded"


@pytest.mark.parametrize('by, sheet, report', [
    ('person', 'a person at the station, not named', 'a person at the station, not named'),
    ({'by': 'person', 'name': 'A. Person'}, 'a person', 'a person (`A. Person`)'),
    ({'by': 'agent', 'name': 'helper'}, 'an agent',
     'an agent (`helper`), approved by `A. Person`')])
def test_who_chose_a_value_is_named_or_said_not_to_be(by, sheet, report):
    """The record keeps `person`; only the words say that nothing named the person."""
    project = Project('Report')
    life = Environment('Life')
    life.add_event('Event', kind='random', duration_s=10.0)
    project.add('Flight', flight(HARDWARE))
    life.add_source('Event', 'Flight', project['Flight'], 'field')
    project.add('Life', life)
    project.add('Record', DerivationRecord('Life', 'Event'))
    project.add('Spec', random())
    project.append_step('Record', 'combine', 'someone.elses_operation', {'test_duration': 120.0},
                        {'test_duration': by}, ['Flight'], ['Spec'])
    accept_no_check(project)
    project.issue_derivation('Record', 'A. Person', specification='Spec', approve_agent=True)
    kept = project['Record'].steps[-1]['chosen']['test_duration']
    assert kept['by'] == (by if by == 'person' else by['by'])
    facts = dict(told.sheet(project['Record'], project['Life'], project)['facts'])
    assert facts['Duration'].endswith(f'on test 2 min (120 s): chosen by {sheet}')
    text = '\n'.join(b['text'] for b in told.derivation_blocks(project) if b['kind'] == 'text')
    # once over the table where most are of the same person, else in the row
    assert (f'set by {report}. ' in text and '| Time on test | 120 s |  |' in text) \
        or f'| Time on test | 120 s | {report} |' in text
    # an agent's part is on the sheet and at the head of the report, with what it chose
    agents = ('An agent, `helper`, chose in step 1, `someone.elses_operation`: Time on test 120 s '
              '(approved by `A. Person`)')
    assert facts.get('Agent') == (agents if sheet == 'an agent' else None)
    assert (f'- {agents}' in text) == (sheet == 'an agent')


def test_the_sheet_counts_its_simulated_sources_and_models():
    project = Project('Report')
    model = flight()
    model.source = SIM
    project.add('Flight', flight())
    project.add('Model', model)
    life = Environment('Life')
    life.add_event('Event', kind='random', duration_s=10.0)
    life.add_source('Event', 'Flight', project['Flight'], 'field')
    life.add_source('Event', 'Model', model, 'model')
    project.add('Life', life)
    project.add('Record', DerivationRecord('Life', 'Event'))
    project.add('Spec', random())
    project.append_step('Record', 'combine', 'someone.elses_operation', {}, {},
                        ['Flight', 'Model'], ['Spec'])
    accept_no_check(project)
    project.issue_derivation('Record', 'A. Person', specification='Spec')
    facts = dict(told.sheet(project['Record'], project['Life'], project)['facts'])
    assert facts['Sources'].startswith('2 records: 1 field, 1 model, 1 simulated')
    assert 'Simulated data: **in it**' in facts['Data in it']


# ---- the right specification ------------------------------------------------------------------


def three_issued(order=(1, 2, 3)):
    """Three specifications a different level each, two issued from records of their own after a
    working profile of each was made, in this order. The working ones were never issued."""
    project = Project('Three')
    for k in order:
        project.add(f'Flight {k}', flight())
        life = Environment(f'Life {k}')
        life.add_event('Event', kind='random', duration_s=10.0)
        life.add_source('Event', f'Flight {k}', project[f'Flight {k}'], 'field')
        project.add(f'Life {k}', life)
        project.add(f'Record {k}', DerivationRecord(f'Life {k}', 'Event'))
        for name, level in ((f'Profile {k}', 0.01 * k), (f'Spec {k}', 0.04 * k)):
            project.add(name, Specification(
                [20.0, 2000.0], np.full((1, 2), level * G ** 2), response_dof=['1Z+'],
                reference_dof=['1Z+'], **DENSITY))
            project.append_step(f'Record {k}', 'combine', 'someone.elses_operation', {}, {},
                                [f'Flight {k}'] if 'Profile' in name else [f'Profile {k}'], [name])
        accept_no_check(project)
        project.issue_derivation(f'Record {k}', 'A. Person', specification=f'Spec {k}')
    return project


def plotted(project, name):
    """The largest value of the first curve of every figure of a report, in g**2/Hz."""
    out = []
    for block in page_blocks(project[name], project):
        for view in block.get('views') or ():
            scale = {'g²/Hz': 1.0, '(m/s²)²/Hz': 1.0 / G ** 2}[view['y']['unit']]
            # what was issued is the solid line; what it came from is dotted and dashed
            issued = next(each for each in view['series'] if not each.get('dash'))
            out.append(float(np.max(issued['y'])) * scale)
    return out


@pytest.mark.parametrize('order', [(1, 2, 3), (3, 1, 2)])
@pytest.mark.parametrize('renamed', [False, True])
def test_every_figure_of_a_report_is_of_its_own_specification(order, renamed):
    """By what the record issued and not by its place in the project."""
    project = three_issued(order)
    names = {k: f'Spec {k}' for k in order}
    if renamed:
        for k in order:
            names[k] = f'Called {k} now'
            project.rename(f'Spec {k}', names[k])
    for k in order:
        report = project.generate_report('specify', name=f'Report {k}', specification=names[k])
        levels = plotted(project, report)
        assert len(levels) >= 2 and np.allclose(levels, 0.04 * k, rtol=1e-3), k
        text = '\n'.join(b.get('text', '') for b in project[report].blocks)
        assert project[f'Record {k}'].seal in text
        assert not any(project[f'Record {j}'].seal in text for j in order if j != k)
    # the report of them all draws each issued one and no working profile
    every = plotted(project, project.generate_report('specify', name='All'))
    assert sorted(set(np.round(every, 4))) == [0.04, 0.08, 0.12]


def test_a_report_of_what_cannot_be_found_is_refused():
    project = three_issued()
    with pytest.raises(ValueError, match="no specification 'Nothing'"):
        project.generate_report('specify', specification='Nothing')
    with pytest.raises(ValueError, match="no specification 'Flight 1'"):
        project.generate_report('specify', specification='Flight 1')
    with pytest.raises(ValueError, match='not of one specification'):
        project.generate_report('modal', specification='Spec 1')
    report = project.generate_report('specify', name='Report', specification='Spec 1')
    project['Spec 1'].ordinate[:] *= 2.0
    with pytest.raises(ValueError, match='another content'):
        page_blocks(project[report], project)
    with pytest.raises(ValueError, match='another content'):
        render_html(project[report], project)
    with pytest.raises(ValueError, match='not as revision A issued it'):
        project.generate_report('specify', specification='Spec 1')
    # and the one made for them all says so, drawing no other in its place
    text = '\n'.join(b.get('text', '') for b in project[
        project.generate_report('specify', name='All')].blocks)
    assert 'does not hold it as it was issued, so nothing is drawn of it' in text


def test_with_nothing_issued_every_specification_is_drawn_under_its_name():
    project = Project('Working')
    for k in (1, 2):
        project.add(f'Spec {k}', Specification(
            [20.0, 2000.0], np.full((1, 2), 0.1 * k * G ** 2), response_dof=['1Z+'],
            reference_dof=['1Z+'], **DENSITY))
    report = project.generate_report('specify', name='Report')
    assert plotted(project, report) == pytest.approx([0.1, 0.2], rel=1e-3)
    assert [b['caption'] for b in project[report].blocks if b['kind'] == 'plot'] == [
        'Spec 1, not issued', 'Spec 2, not issued']


# ---- what the steps recorded, and no default label ----------------------------------------------

STATED = {'coverage': 0.95, 'confidence': 0.5, 'k': 2.0, 'above_db': 3.0}


def rows_of(operation, params, spec=None, kind='random', **said):
    """The entries of the sheet of a specification this operation made."""
    p = Project('Rows')
    p.add('Flight', flight())
    life = Environment('Life')
    life.add_event('Event', kind=kind, duration_s=10.0)
    life.add_source('Event', 'Flight', p['Flight'], 'field')
    p.add('Life', life)
    p.add('Record', DerivationRecord('Life', 'Event'))
    p.add('Spec', random() if spec is None else spec)
    p.append_step('Record', 'combine', operation, params, dict.fromkeys(params, 'default'),
                  ['Flight'], ['Spec'], **said)
    accept_no_check(p)
    p.issue_derivation('Record', 'A. Person', specification='Spec')
    return dict(told.sheet(p['Record'], life, p)['facts'])


@pytest.mark.parametrize(('operation', 'params', 'first'), [
    ('project.derive_specification', {'statistic': 'tolerance'}, 'Tolerance limit 95 / 50'),
    ('project.derive_specification', {'statistic': 'distribution_free'},
     'Distribution-free limit 95 / 50'),
    ('project.derive_specification', {'statistic': 'mean_k'}, 'Mean plus k sigma, k 2'),
    ('project.derive_specification', {'statistic': 'mean_db'}, 'Mean plus a margin of 3 dB'),
    ('project.derive_specification', {'statistic': 'envelope'}, 'Envelope'),
    ('project.derive_reference_matrix', {'statistic': 'tolerance', 'method': 'annex',
                                          'combine_by': 'annex'},
     "The records' weighted average, no statistic"),
    ('project.derive_table_reference', {'statistic': 'tolerance', 'method': 'annex',
                                          'combine_by': 'annex'},
     "The records' weighted average, no statistic"),
    ('project.derive_table_reference', {'statistic': 'tolerance', 'method': 'limit_rebuild'},
     'Tolerance limit 95 / 50'),
    ('project.derive_limit_rebuild', {'statistic': 'envelope'}, 'Envelope'),
    ('project.damage_test', {'together': 'series'}, 'The spectrum that does the summed damage'),
    ('project.life_damage', {'together': 'series'},
     'The sum of the damage of the events, no statistic'),
])
def test_the_statistic_is_the_one_used_or_the_method_that_has_none(operation, params, first):
    said = rows_of(operation, {**STATED, **params})['Statistic']
    assert said.startswith(first), said
    assert ('Tolerance' in said) == (first.startswith('Tolerance'))


@pytest.mark.parametrize('kind', ['random', 'shock', 'random_and_tones', 'replication'])
def test_no_kind_of_specification_is_given_a_statistic_no_step_used(kind):
    spec = {'random': random, 'shock': shock, 'random_and_tones': tones,
            'replication': record_of_motion}[kind]()
    said = rows_of('someone.elses_operation', {'level': 3}, spec, kind)
    assert said['Statistic'] == ('None named; the sources were combined by '
                                 '`someone.elses_operation`')
    assert said['Margin'] == 'No step added one'
    assert said['Duration'].endswith(
        'on test 0.999 s, the length of the waveform' if kind == 'replication'
        else 'no step set a time on test')


@pytest.mark.parametrize('fill', ['independent drives', 'the smallest total drive'])
def test_a_fill_of_the_cross_terms_is_named_as_no_statistic(fill):
    said = rows_of('project.reference_from_levels', {'cross': 'minimum_drive'}, several(),
                   quality=[{'record': 'Flight', 'cross_terms': fill}])
    assert said['Statistic'] == f'The cross terms by a fill, no statistic: {fill}'
    assert fill in said['Between channels'] and 'coherence' in said['Between channels']


def test_a_margin_from_a_table_says_what_became_of_its_workmanship_floor():
    """By the field of the step, and not applied where a step has none."""
    chosen = {'params': {'margin_db': 3.0}, 'presets': [
        {'name': 'nasa_qualification', 'reference': 'A table', 'sets': {'margin_db': 3.0}}]}
    plain = rows_of('project.add_margin', **chosen)['Margin']
    assert "the table's minimum workmanship floor was not applied" in plain
    applied = rows_of('project.add_margin', **chosen, quality=[
        {'record': 'Flight', 'minimum_workmanship': 'applied from 20 to 2000 Hz'}])['Margin']
    assert "the table's minimum workmanship floor was applied from 20 to 2000 Hz" in applied
    own = {**chosen, 'presets': [{'name': 'Margin stated', 'reference': '',
                                  'sets': {'margin_db': 3.0}}]}
    assert 'workmanship' not in rows_of('project.add_margin', **own)['Margin']


def test_the_reason_a_person_typed_for_a_margin_is_on_the_sheet():
    given = {'margin_db': 3.0, 'reason': 'Two flights only; more to come.'}
    said = rows_of('project.add_margin', params=given)['Margin']
    assert 'Reason: `Two flights only; more to come.`' in said
    assert 'Reason' not in rows_of('project.add_margin', params={'margin_db': 3.0})['Margin']


@pytest.fixture
def in_utc(monkeypatch):
    """The clock of the computer that prints is set to UTC."""
    monkeypatch.setenv('TZ', 'UTC')
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_a_time_is_printed_to_the_minute_and_says_its_zone(in_utc):
    from hertzforge.core.wording import when_said

    assert when_said('2026-12-24T10:24:42+00:00') == '2026-12-24 10:24 UTC'
    assert when_said('2026-12-24T03:24:42-07:00') == '2026-12-24 10:24 UTC'
    assert when_said('2026-12-24T10:24:42') == '2026-12-24 10:24'
    assert when_said('this morning') == 'this morning'


def test_a_shock_says_what_its_limit_lines_are():
    held = ShockSpecification.from_breakpoints([10.0, 100.0], [10.0, 100.0], '1Z+', q=10.0,
                                               per_octave=3, ordinate_unit='g',
                                               abort=(-3.0, 6.0))
    (plot,) = [b for b in sheet_of(issued('shock', held)) if b['kind'] == 'plot']
    assert plot['caption'].endswith('; the level solid, abort limits dotted')


def test_a_number_is_printed_to_six_figures_and_said_to_be():
    project = issued('random', random(), {'band': [33.370996354250856, 2000.0]})
    said = '\n'.join(b.get('text', '') for b in told.derivation_blocks(project))
    assert '33.371' in said and '33.370996354250856' not in said
    assert 'Readings here are to four figures and settings to six; the record holds them whole' in said


def from_origins(*labels, origins=None, geometry=False):
    """A project with a random specification issued from a source of each of `labels`, whose origin
    is stated as the one of `origins` beside it, and from a geometry where asked."""
    p, life = Project('Origins'), Environment('Life')
    life.add_event('Event', kind='random', duration_s=10.0)
    names = [f'Flight {k + 1}' for k in range(len(labels))]
    for name, label, origin in zip(names, labels, origins or [''] * len(labels), strict=True):
        p.add(name, flight(label))
        life.add_source('Event', name, p[name], 'field', origin=origin)
    p.add('Life', life)
    p.add('Record', DerivationRecord('Life', 'Event'))
    if geometry:
        p.add('Shape', Geometry([1, 2], np.zeros((2, 3))))
        life.add_source('Event', 'Shape', p['Shape'], 'field')
    spec = random()
    p._carry_label(spec, names)
    p.add('Spec', spec)
    p.append_step('Record', 'combine', 'any.combine', {}, {},
                  [*names, *(['Shape'] if geometry else [])], ['Spec'])
    accept_no_check(p)
    p.issue_derivation('Record', 'A. Person', specification='Spec')
    return p


ORIGINS = {
    'simulated': ((HARDWARE, SIM, None), None, 'SIMULATED',
                  'Simulated data: **in it**, origin not stated for `Flight 3`'),
    'stated simulated': ((HARDWARE, None), ('', 'simulated'), 'SIMULATED',
                         'Simulated data: **in it**'),
    'measured': ((HARDWARE, HARDWARE), None, '', 'Simulated data: none'),
    'stated measured': ((HARDWARE, None), ('', 'measured'), '', 'Simulated data: none'),
    'not stated': ((HARDWARE, None, None), None, 'ORIGIN NOT STATED',
                   'Simulated data: not ruled out, origin not stated for `Flight 2`, `Flight 3`')}


@pytest.mark.parametrize('geometry', [False, True])
@pytest.mark.parametrize('state', ORIGINS)
def test_the_banner_and_the_sheet_say_where_the_data_is_from(state, geometry):
    """One of three things, and a geometry never changes which."""
    labels, origins, banner, said = ORIGINS[state]
    project = from_origins(*labels, origins=origins, geometry=geometry)
    blocks = told.derivation_blocks(project)
    row = next(line for line in blocks[0]['text'].splitlines() if line.startswith('| Data in it'))
    assert f'| {said}; Inherited tables' in row
    report = Report('Report', blocks, marking='')
    assert origin_banner(report) == banner
    assert ('simulated data not ruled out' in standing_words(report)) == (state == 'not stated')


@pytest.mark.parametrize(('state', 'marking'), [
    ('simulated', ''), ('measured', ''), ('not stated', ''), ('not stated', 'MARKED'),
    ('simulated', 'SIMULATED')])
def test_every_page_of_an_exported_report_has_the_banner_of_its_origin(state, marking, tmp_path):
    """At head and foot, beside the marking a person typed and once where they are the same."""
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    labels, origins, banner, _said = ORIGINS[state]
    project = from_origins(*labels, origins=origins)
    project.add('Printed', Report('Report', told.derivation_blocks(project), marking=marking))
    project.export_report_pdf('Printed', str(tmp_path / 'report.pdf'))
    every = said_on_each_page(tmp_path / 'report.pdf')
    assert len(every) >= 2
    for page in every:
        # the head is letterspaced, which is read back with spaces in its words
        close = ''.join(page.split())
        for words in ('SIMULATED', 'ORIGIN NOT STATED', 'MARKED'):
            assert close.count(words.replace(' ', '')) == 2 * (words in (banner, marking)), words
        assert ('In it: simulated data not ruled out' in page) == (state == 'not stated')


def of_a_simulated_record(origin):
    """A specification derived from the PSDs of a record a person said is simulated, which have no
    label of their own, with `origin` stated for the PSDs in the event that uses them."""
    p = Project('Origins')
    t = np.arange(4096) / 1024.0
    record = TimeHistory(t, [np.random.default_rng(1).standard_normal(t.size)],
                         response_dof=['1Z+'], ordinate_dim='acceleration', ordinate_unit='g')
    p.add('Run', record)
    psds = p.compute_psds('Run')
    assert p['Run'].source is None and p[psds].source is None
    life = Environment('Life')
    life.add_event('Before', kind='random', duration_s=10.0)
    life.add_source('Before', 'Run', p['Run'], 'field', origin='simulated')
    life.add_event('Event', kind='random', duration_s=10.0)
    life.add_source('Event', psds, p[psds], 'field', origin=origin)
    p.add('Life', life)
    p.add('Record', DerivationRecord('Life', 'Event'))
    p.add('Spec', random())
    p.append_step('Record', 'combine', 'any.combine', {}, {}, [psds], ['Spec'])
    for each in open_findings(p, p['Record'], life, life.event('Event'), 'Spec'):
        p['Record'].accept(each.finding, 'A. Person', 'Seen.', of=named_content(p, each.finding))
    p.issue_derivation('Record', 'A. Person', specification='Spec')
    return p, psds


@pytest.mark.parametrize('origin', ['', 'measured'])
def test_what_was_computed_from_a_simulated_record_is_marked_whatever_was_stated(origin, tmp_path):
    """The report asks the one function the check, the seed and the series ask."""
    project, psds = of_a_simulated_record(origin)
    assert rests_on_simulated(project, 'Spec')
    held = told.content(project['Record'], project['Life'], project)
    marks = held['title']['marks']['simulated']
    assert marks['in'] == [psds] and marks['silent'] == []
    assert not any(psds in each for each in marks['unknown'])
    assert not any('measured or simulated' in each for each in held['limits'])
    blocks = told.derivation_blocks(project)
    row = next(line for line in blocks[0]['text'].splitlines() if line.startswith('| Data in it'))
    assert '| Simulated data: **in it**; Inherited tables' in row
    text = '\n'.join(block.get('text', '') for block in blocks)
    assert f'Simulated data is in it: `{psds}`' in text
    assert f'| `{psds}` | field, simulated |' in text, 'and not as it was stated'
    report = Report('Report', blocks, marking='')
    assert origin_banner(report) == 'SIMULATED'
    project.rename('Spec', 'Called Else')
    assert told.content(project['Record'], project['Life'], project)['title']['marks'][
        'simulated']['in'] == [psds]
    project.rename('Called Else', 'Spec')
    try:
        find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    project.add('Printed', report)
    project.export_report_pdf('Printed', str(tmp_path / 'report.pdf'))
    every = said_on_each_page(tmp_path / 'report.pdf')
    assert len(every) >= 2
    assert all(''.join(page.split()).count('SIMULATED') == 2 for page in every)


@pytest.mark.parametrize('channels, form', [(1, 'a power spectral density'),
                                            (2, 'a spectral density matrix')])
def test_a_matrix_is_called_one_in_the_report_and_in_the_plan(channels, form):
    project = issued('random', matrix(channels, 3), MANY)
    assert told.content(project['Record'], project['Life'], project)['title']['form'] == form
    assert project['Life'].plan(project)[0]['form'] == form
    (event,) = _events_of(project['Life'], project)
    assert event['form'] == form


def _generated(p):
    p.add('Flight', flight(HARDWARE))
    return p.compute_psds(
        p.generate_signal('Flight', 'random', duration=2.0, sample_rate=8192.0, seed=1))


def _solved(p):
    from test_fem import ALUMINUM, square_plate

    from hertzforge.core.fem import GroupProperties

    geometry = square_plate(4).geometry()
    geometry.group_properties = {int(geometry.group_id[0]): GroupProperties(ALUMINUM, 0.01)}
    p.add('Plate', geometry)
    return p.solve_modes('Plate', num_modes=8)


@pytest.mark.parametrize('make, model', [(_generated, 'none'), (_solved, '**in it**')])
def test_what_is_generated_or_solved_says_so_on_the_sheet(make, model):
    """Labelled as it is made: a generated signal is simulated though its spectrum was measured,
    and a solved model's modes are a model's result."""
    p, life = Project('Origins'), Environment('Life')
    life.add_event('Event', kind='random', duration_s=10.0)
    made = make(p)
    life.add_source('Event', made, p[made], 'lab')
    p.add('Life', life)
    p.add('Record', DerivationRecord('Life', 'Event'))
    spec = random()
    p._carry_label(spec, [made])
    p.add('Spec', spec)
    p.append_step('Record', 'combine', 'any.combine', {}, {}, [made], ['Spec'])
    # that nobody looked for faults in the signal is another test's
    for each in open_findings(p, p['Record'], life, life.event('Event'), 'Spec'):
        if each.accepts:
            p['Record'].accept(each.finding, 'A. Person')
    p.issue_derivation('Record', 'A. Person', specification='Spec')
    blocks = told.derivation_blocks(p)
    row = next(line for line in blocks[0]['text'].splitlines() if line.startswith('| Data in it'))
    assert 'Simulated data: **in it**;' in row and f'Model predictions: {model}' in row
    assert origin_banner(Report('Report', blocks, marking='')) == 'SIMULATED'


def test_the_sheet_says_one_coherence_where_every_pair_has_it():
    said = sheet_of(issued('random', matrix(3, 3), MANY))[0]['text']
    assert 'coherence 0.09;' in said and '0.09 to' not in said


# ---- what a step or an issue records, said where it is there --------------------------------------


def swept():
    """One sine swept over two octaves."""
    return SineSweepSpecification(
        [SineTone('Sweep', 0.0, [20.0, 80.0], np.full((2, 1), 2.0 * G), [0], [2.0])], ['1Z+'],
        ordinate_dim='acceleration', ordinate_unit='g')


def test_the_sheet_of_a_swept_sine_says_its_levels_its_sweep_and_its_tolerance():
    held = {'band_hz': [20.0, 80.0], 'segments': [
        {'low_hz': 20.0, 'high_hz': 40.0, 'quantity': 'velocity', 'level': 0.5},
        {'low_hz': 40.0, 'high_hz': 80.0, 'quantity': 'acceleration', 'level': 2.0 * G}],
        'crossovers_hz': [40.0], 'notches': [
            {'kind': 'hand', 'low_hz': 50.0, 'high_hz': 60.0, 'deepest_db': 6.0,
             'deepest_hz': 55.0, 'reason': 'a mode of the structure'}],
        'sweep': {'rate': 2.0, 'unit': 'oct/min', 'law': 'log', 'direction': 'up', 'sweeps': 1,
                  'seconds_each': 60.0},
        'sine_tolerance_db': {'alarm': 1.5, 'abort': 3.0}, 'test_seconds': 60.0}
    text, _report, _page = told_of('random', swept(), quality=[{'record': 'Flight', **held}])
    for said in ('2 oct/min, up, 1 sweep, 60 s each', ('20 to 40 Hz: velocity 0.5000 m/s peak; '
                 '40 to 80 Hz: acceleration 2.000 g peak'), 'a mode of the structure', '6 dB at 55 Hz',
                 'alarm ±1.5 dB, abort ±3 dB', 'on test 60 s'):
        assert said in text, said
    # the rows of the object's own segments, dozens on a smooth sweep, would say it all again
    assert '### Tones' not in text
    without = told_of('random', swept())[0]
    assert 'oct/min' not in without and '### Tones' in without


LINK = {'derivation': 'Climb Record', 'environment': 'Life', 'event': 'Climb', 'duration_s': 30.0,
        'occurrences': 2, 'revision': 'A', 'sha256': 'ab' * 32,
        'products': [{'name': 'Climb Matrix', 'sha256': 'cd' * 32}],
        'records': [{'name': 'Climb Run', 'sha256': 'ef' * 32, 'label': SIM}],
        'steps': [{'step': 0, 'stage': 'combine', 'operation': 'project.combine_sources',
                   'read': ['Climb Run'], 'made': ['Climb Matrix'], 'note': ''}],
        'open': [{'finding': 'Something seen', 'severity': 'look', 'effect': ''}]}


def text_of(p):
    return [in_units(b['text'], SYSTEMS['m-kg-N-s (g)']) for b in told.derivation_blocks(p)
            if b['kind'] == 'text']


def test_the_report_has_the_derivations_it_rests_on_with_the_events_of_each():
    p = issued('random', several())
    assert 'Derivations It Rests On' not in '\n'.join(text_of(p))
    p['Record'].issued['chain'] = [LINK]
    text = '\n'.join(text_of(p))
    part = text.split('### Derivations It Rests On')[1].split('\n### ')[0]
    for said in ('Climb Record', 'Climb` of `Life', '30 s', 'Climb Matrix', 'Climb Run',
                 'revision A', '1 finding open', 'step 1: Combine Sources'):
        assert said in part, said
    assert 'ab' * 32 not in text and 'project.combine' not in part
    # and the sheet says the event it is of, whose own name is not this one's
    assert re.search(r'\| Events in it \| `Climb` 60 s', text)


def test_the_sheet_names_every_event_it_covers_and_their_total_time():
    counted = [{'event': name, 'seconds': seconds, 'share': share, 'matrices': [f'{name} Run'],
                'listed': True} for name, seconds, share in (
                    ('Cruise', 90.0, 0.75), ('Climb', 30.0, 0.25))]
    sheet, report, _page = told_of('random', several(), quality=[
        {'record': 'Flight', 'events_counted': counted}])
    assert 'Events in it | `Cruise` 90 s, `Climb` 30 s; 2 min (120 s) in all' in sheet
    assert 'The 1 pair of 2 channels has a cross term; coherence 0.25' in sheet
    part = report.split('### Events Combined')[1].split('\n### ')[0]
    assert '`Cruise Run`' in part and '| 75 |' in part and 'in all' in part


def test_a_margin_is_said_as_asked_and_as_delivered():
    words = '3 dB asked, 0.4 dB delivered at 2Z+: the cap held it'
    held = {'margin': {'asked_db': 3.0, 'delivered_db': {'1Z+': 3.0, '2Z+': 0.4}, 'least_db': 0.4,
                       'words': words}}
    sheet, _report, _page = told_of('random', several(), {'margin_db': 3.0}, quality=[{'record': 'Flight', **held}])
    assert f'As delivered: {words}' in sheet


def test_a_tailored_revision_says_its_policy_and_what_fell_outside_it(in_utc):
    p = issued('random', random())
    assert 'Tailored' not in '\n'.join(text_of(p))
    p['Record'].issued['tailoring'] = {
        'article': {'object': 'Bracket'}, 'done': [], 'inside': False, 'series': [],
        'policies': [{'name': 'Policy', 'sha256': 'ab' * 32, 'signed_by': 'A. Person',
                      'signed_at': '2026-12-24T12:02:19+00:00', 'not_standing': ''}],
        'outside': [{'step': 2, 'operation': 'project.tailor_notches',
                     'reason': 'a notch 9 dB deep, against 6 dB allowed',
                     'accepted_by': {'by': 'person', 'name': 'B. Person'},
                     'accepted_at': '2026-12-24T13:05:00+00:00', 'text': 'Seen on the table.'}],
        'says': 'Tailored by Tailor Notches, under the policy Policy*, outside it in 1 place'}
    text = '\n'.join(text_of(p))
    assert re.search(r'\| Tailored \| Tailored by Tailor Notches, under the policy Policy\\\*', text)
    assert '`a notch 9 dB deep, against 6 dB allowed`; accepted by `B. Person`, ' \
           '2026-12-24 13:05 UTC: `Seen on the table.`' in text
    assert 'ab' * 32 not in text and 'T13:05' not in text


def test_one_record_with_a_stated_deviation_says_both():
    held = {'one_record_stated_db': 3.0, 'limit': [
        {'statistic': 'tolerance', 'records': 1, 'k': 1.645, 'sigma_db': 3.0}]}
    sheet, _report, _page = told_of('random', random(), {'statistic': 'tolerance'}, quality=[{'record': 'Flight', **held}])
    assert '1 record, with a stated deviation of 3 dB' in sheet


def test_a_waveform_says_what_was_done_to_the_record_it_is_from():
    held = {'part_kept_s': [1.0, 3.0], 'of_seconds': 10.0, 'taper_s': 0.05, 'scale': 1.0,
            'filters': {'high_pass_hz': 5.0, 'low_pass_hz': None, 'order': 4},
            'test_seconds': 2.0, 'peaks': [
                {'quantity': 'displacement', 'channel': '1Z+', 'value': 0.02, 'limit': 0.0125,
                 'within': False}]}
    wave = TransientSpecification(np.arange(200) * 0.01, np.sin(np.arange(200) * 0.1)[None],
                                  response_dof=['1Z+'], ordinate_dim='acceleration',
                                  ordinate_unit='m/s**2')
    sheet, _report, _page = told_of('replication', wave, quality=[{'record': 'Flight', **held}])
    for said in ('1 to 3 s of a record of 10 s', 'high-pass 5 Hz, order 4', '0.05 s at each end',
                 '**over it**'):
        assert said in sheet, said
    assert 'low-pass' not in sheet


def views_of(project):
    name = project.generate_report('specify_sheet')
    return [view for block in page_blocks(project[name], project)
            for view in block.get('views', ())]


def test_a_tone_stands_up_from_the_foot_of_its_plot_and_nothing_is_drawn_along_it():
    """A dash two hertz wide was all there was to see, over a line at the foot that read as a level
    held at every frequency."""
    tone = SineSweepSpecification(
        [SineTone('Tone 1', 0.0, [100.0, 102.0], np.full((2, 1), 0.3 * G), [0], [0.1])], ['1Z+'],
        ordinate_dim='acceleration', ordinate_unit='g')
    (view,) = views_of(issued('random_and_tones', tone))
    # nothing else is drawn: what only held the axis open showed as specks at its corners
    (level,) = view['series']
    y = np.asarray(level['y'])
    assert y[0] == y[-1] < y.max() == pytest.approx(0.3)
    assert np.all(np.diff(level['x']) > 0.0)
    assert view['x_home'] == pytest.approx([50.0, 200.0])


def test_a_small_plot_opens_on_frequencies_its_axis_has_a_number_at():
    narrow = Specification(
        [1250.0, 1575.0], np.full((2, 2), 0.1 * G ** 2), response_dof=['1Z+', '2Z+'],
        reference_dof=['1Z+', '2Z+'], **DENSITY)
    assert [view['x_home'] for view in views_of(issued('random', narrow))] == [
        [1000.0, 2000.0]] * 2
    assert all('x_home' not in view or view['x_home'][0] == pytest.approx(20.0)
               for view in views_of(issued('random', several())))


def test_a_sweep_has_its_plot_and_a_table_of_the_points_its_level_turns_at():
    """Sixty rows, one a line of the sweep, left no room for the plot."""
    f = np.geomspace(5.0, 500.0, 61)
    level = np.where(f < 50.0, 2.0 * G * (f / 50.0) ** 2, 2.0 * G)
    spec = SineSweepSpecification(
        [SineTone('Sweep', 0.0, f, level[:, None], [1] * 60, [2.0] * 60)], ['1Z+'],
        ordinate_dim='acceleration', ordinate_unit='g')
    project = issued('random', spec, quality=[{'record': 'Flight', 'segments': [
        {'low_hz': 5.0, 'high_hz': 500.0, 'quantity': 'acceleration', 'level': 2.0 * G}]}])
    page = told.sheet(project['Record'], project['Life'], project)
    assert 3 <= len(page['table']['rows']) <= 4
    assert len(views_of(project)) == 1


#: what a finding is called, in the words, the numbers and the capitals the service has them in
FINDING = ('Profile higher over its limit than wanted (Drop A shock limit): 12.73 dB over the limit '
           'at 1903 Hz, against 6; MIL-STD-810H Method 527.2, WWW; ')


def test_no_text_of_a_sheet_takes_more_lines_than_it_is_given(tmp_path):
    """The Findings row came out a line short, by how long its text was: a space in the letters of
    code is as wide as a letter of them. Every length here, each a few letters on from the last, in
    both letters and up to six times the longest a sheet has had."""
    try:
        chrome = find_chrome()
    except RecordError as error:
        pytest.skip(str(error))
    texts = [''.join(f'`{part}`, ' if code == 1 or (code == 2 and k % 2) else part
                     for k, part in enumerate(re.findall('.{1,90}(?: |$)', (FINDING * 16)[:size])))
             for code in range(3) for size in range(60, 2000, 67)]
    project = issued('random', random())
    first = told.derivation_blocks(project)[0]
    project.add('Printed', Report('Before', [{**first, 'text': (
        '| Item | As recorded |\n| --- | --- |\n'
        + '\n'.join(f'| Findings | {each} |' for each in texts))}]))
    drawn = project._viewer_export('Printed'), render_html(project['Printed'], project)
    script = """(() => { const r = [...document.querySelectorAll('tr')].slice(1);
      return r.length ? r.map(each => each.getBoundingClientRect().height) : null })()"""
    for style, html in zip(one_page.DRAWN, drawn, strict=True):
        (tmp_path / 'page.html').write_text(html, encoding='utf-8')
        browser = _Chrome(chrome, 1000, 1000)
        try:
            browser.call('Emulation.setDeviceMetricsOverride', {
                'width': round(one_page.WIDTH), 'height': 1000, 'deviceScaleFactor': 1,
                'mobile': False})
            browser.call('Emulation.setEmulatedMedia', {'media': 'print'})
            browser.call('Page.enable')
            browser.call('Page.navigate', {'url': (tmp_path / 'page.html').as_uri()})
            deadline, last = time.monotonic() + 30, None
            while (now := browser.evaluate(script)) is None or now != last:
                assert time.monotonic() < deadline, 'the page did not draw'
                last = now
                time.sleep(0.4)
        finally:
            browser.close()
        over = [one_page._facts(style, [('Findings', text)]) - style.rules - style.row - high
                for text, high in zip(texts, now, strict=True)]
        assert min(over) > -1.0
        # a letter's width is its kind's and not its own, so a long text is given a line or two more
        assert max(over) < 3 * style.line


def test_a_number_of_shocks_set_by_a_step_of_its_own_is_on_the_sheet():
    project = issued('shock', shock(), then=[('project.set_number_of_shocks', {
        'specification': 'Spec', 'number_of_shocks': 3, 'each': 'each_axis_and_direction',
        'reason': ''})])
    sheet = in_units(told.derivation_blocks(project)[0]['text'], SYSTEMS['m-kg-N-s (g)'])
    assert '| Shocks | 3 shocks each axis and direction |' in sheet


def test_controls_in_several_units_each_say_their_own():
    """Six motions of a table were drawn over one line that gave them all in g²/Hz, and the rms of
    the three rotations was on no sheet."""
    own = np.full(2, 0.1)
    spec = Specification(
        [20.0, 200.0], np.array([own * G ** 2, own]), response_dof=['Z+', 'RX+'],
        reference_dof=['Z+', 'RX+'],
        ordinate_dim=['acceleration**2/frequency', 'angular_acceleration**2/frequency'],
        ordinate_unit=['(m/s**2)**2/Hz', '(rad/s**2)**2/Hz'])
    project = issued('random', spec)
    assert [view['title'] for view in views_of(project)] == [
        'Z+ (g²/Hz)', 'RX+ ((rad/s²)²/Hz)']
    said = in_units(told.derivation_blocks(project)[0]['text'], SYSTEMS['m-kg-N-s (g)'])
    assert 'Overall rms: Z+ 4.243 g, RX+ 4.243 rad/s²' in said
    # and where all are in one, the line under them says it once
    assert [view['title'] for view in views_of(issued('random', several()))] == ['1Z+', '2Z+']


def the_file(html):
    """The name and the SHA-256 the report's page gives for the file of its points."""
    text = page_text(html)
    name, = set(re.findall(r'the table file (?:<code[^>]*>|`)([^<`]+)', text))
    sha256, = set(re.findall(r'SHA-256 of the file: (?:<code[^>]*>|`)([0-9a-f]{64})', text))
    return name, sha256


def as_report(project):
    project.add('Printed', Report('Printed', told.derivation_blocks(project)))
    return project


@pytest.mark.parametrize(('channels', 'lines'), [(4, 5000), (4, 5001)])
def test_every_point_is_in_the_report_or_in_the_file_beside_it(tmp_path, channels, lines):
    """Up to 20,000 points the report lists them; past that it says how many there are, and the file
    it names, whose hash it gives, has each with its limits and units."""
    project = as_report(issued('random', even(channels, lines), MANY))
    spec, path = project['Spec'], tmp_path / 'Derivation.html'
    project.export_report('Printed', path)
    level = np.real(spec.ordinate) / G ** 2
    if channels * lines <= points_file.PRINTED:
        rows = [row for row in listed(project) if row.startswith('| ')][2:]
        said = np.array([[float(cell.split(':')[1]) for cell in row.split('|')[2:-1]]
                         for row in rows])
        assert np.allclose(said.T, np.real(spec.ordinate), rtol=1e-6)
        assert [each.name for each in tmp_path.iterdir()] == ['Derivation.html']
        return
    assert not [row for row in listed(project) if row.startswith('|')]
    name, sha256 = the_file(path.read_text('utf-8'))
    assert name == f'Derivation.html.points {sha256[:12]}.csv'
    data = (tmp_path / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == sha256
    head, *rows = csv.reader(data.decode('utf-8').splitlines())
    assert head == ['Control', 'Frequency [Hz]', 'Level [g²/Hz]', *(
        f'{words} [g²/Hz]' for words in told.LIMIT_WORDS.values())]
    assert len(rows) == channels * lines
    for k, control in enumerate(spec.response_dof):
        own = np.array([row[1:] for row in rows if row[0] == control], float)
        assert np.allclose(own[:, 0], spec.abscissa, rtol=1e-12)
        assert np.allclose(own[:, 1], level[k], rtol=1e-12)
        for column, limit in enumerate(told.LIMIT_WORDS, 2):
            assert np.allclose(own[:, column], spec.limits[limit][k] / G ** 2, rtol=1e-12)
    assert f'{channels * lines} points' in page_text(path.read_text('utf-8'))


def test_the_sheet_says_where_the_points_it_has_no_room_for_are():
    over, under = (sheet_of(issued('random', even(4, lines), MANY))[0]['text']
                   for lines in (5001, 5000))
    assert 'the table file of the derivation report has them' in over
    assert 'the derivation report lists them' in under


def test_a_report_of_64_controls_at_3200_lines_can_still_be_printed(tmp_path):
    """Its plots are drawn with fewer lines than it has, and a notch one line wide is still there."""
    path, spec = tmp_path / 'Wide.html', even(64, 3200)
    spec.ordinate[5, 1601] /= 1000.0
    as_report(issued('random', spec, MANY)).export_report('Printed', path)
    assert path.stat().st_size < 5e6
    assert 'drawn at no more than 375 lines a channel' in page_text(path.read_text('utf-8'))
    views = [view for block in read_viewer(path.read_text('utf-8'))['blocks']
             for view in block.get('views', []) if view['view'] == 'spectrum']
    lows = {float(view['series'][0]['y'].min() * G ** 2) for view in views}
    assert any(np.isclose(low, float(np.real(spec.ordinate[5, 1601])) * scale, rtol=1e-3)
               for low in lows for scale in (1.0, G ** 2, G ** 4))
    (beside,) = tmp_path.glob('Wide.html.points *.csv')
    assert beside.read_text('utf-8').count('\n') == 64 * 3200 + 1


def test_a_report_is_not_written_where_its_points_cannot_go_beside_it(tmp_path):
    """Not over a file that is something else, and not without the specification it is of; the
    file of an earlier export is there to stay."""
    project = as_report(issued('random', even(4, 5001), MANY))
    path = tmp_path / 'Out.html'
    beside = tmp_path / next(iter(points_file.files(project['Printed'], project, 'Out.html')))
    beside.write_text('A person\'s own table\n')
    with pytest.raises(ValueError, match=f'{re.escape(beside.name)} is there already'):
        project.export_report('Printed', path)
    assert beside.read_text() == 'A person\'s own table\n' and not path.exists()
    beside.unlink()
    project.export_report('Printed', path)
    project.export_report('Printed', path)
    project['Spec'].ordinate = project['Spec'].ordinate * 2.0
    with pytest.raises(ValueError, match='Generate the report again'):
        project.export_report('Printed', tmp_path / 'Later.html')
    assert not (tmp_path / 'Later.html').exists()


def test_the_points_go_beside_a_report_the_service_exports_and_one_it_issues(tmp_path):
    from hertzforge.service import reports

    project = as_report(issued('random', even(4, 5001), MANY))
    answer = reports.export(project, {'name': 'Printed', 'path': str(tmp_path / 'Out.html'),
                                      'anyway': True})
    (out,) = tmp_path.glob('Out.html.points *.csv')
    assert answer['files'] == [str(out)]
    assert f'Its points are in {out.name}, beside it.' in answer['note']
    printed = tmp_path / 'Issued.pdf'
    printed.write_bytes(b'%PDF-1.4')
    project.report_features('Printed', enable=['report_identity'])
    project.report_identity('Printed', number='HF-001', revision='A', laboratory='The lab', address='1 Road', location='Bay 2', customer='Someone', contact='A person', received='2026-11-01', tested='2026-11-02', issued='2026-11-03', authorized=['B. Signer'])
    reports.issue(project, {'name': 'Printed', 'step': 'begin', 'anyway': True})
    answer = reports.issue(project, {'name': 'Printed', 'step': 'record', 'path': str(printed)})
    (beside,) = tmp_path.glob('Issued.pdf.points *.csv')
    assert answer['files'] == [str(beside)]
    assert beside.read_bytes() == out.read_bytes()


def test_a_saved_report_still_writes_its_points(tmp_path):
    project = as_report(issued('random', even(4, 5001), MANY))
    project.save(tmp_path / 'P.hforge')
    Project.open(tmp_path / 'P.hforge').export_report('Printed', tmp_path / 'Out.html')
    assert list(tmp_path.glob('Out.html.points *.csv'))


def test_what_a_person_typed_into_a_step_is_one_statement_of_the_report():
    from hertzforge.report.derivation_body import clauses

    typed = 'Lab check: under 1.3 dB below 1 kHz; 6.4 dB above it'
    note = f'6 dB on the profile, for the error of the map: {typed}. Nothing was cut; no line was added'
    assert clauses(note, [typed]) == [
        note.split('. Nothing')[0], 'Nothing was cut', 'no line was added']


def test_a_value_a_person_set_is_not_said_to_be_the_projects_own():
    """The project's own rule fills in what nobody set; what somebody did is theirs."""
    from hertzforge.core.derivation import STAGES
    from hertzforge.report.derivation_body import settings_text

    of = {'step': 5, 'operation': 'project.shape_profile'}
    values = {'max_breakpoints': 7, 'max_overshoot_db': 3.0}
    held = {'title': {'kind': None}, 'environment_choices': [], 'presets': [
                {**of, 'name': "Fewest flat segments and ramps, this project's own",
                 'reference': '', 'sets': values}],
            'stages': {**{each: [] for each in STAGES},
                       'shape': [{**of, 'read': [], 'params': values}]},
            'choices': [{**of, 'param': 'max_breakpoints', 'by': 'person', 'name': 'A. Person'}],
            'defaults': [{**of, 'param': 'max_overshoot_db', 'by': 'default'}]}
    said = settings_text(held, {}, lambda each: each.get('name', ''),
                         lambda step: step['params'], str, str)
    rows = {row.split('|')[2].strip(): row for row in said.splitlines() if row.count('|') > 3}
    (typed,), (left,) = ([row for name, row in rows.items() if word in name]
                         for word in ('Breakpoints', 'Overshoot'))
    assert "project's own" not in typed and 'A. Person' in typed
    assert "project's own" in left and 'default' in left
