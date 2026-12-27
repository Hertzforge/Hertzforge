"""The seeds of the modules with several controls or a drive file: what an issued specification
fills of each setup, read back the way the module reads it and compared with what was issued
(levels, lines, units, tolerances, marks), and what each seed refuses or leaves open, in words.

The seeded setups that run on the simulator are in `test_seeds`. Everything here is synthetic."""

from __future__ import annotations

import os
import tempfile

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge.core.data import (
    SIM,
    ShockSpecification,
    Specification,
    TimeHistory,
    TransientSpecification,
)
from hertzforge.core.environment import content_hash
from hertzforge.core.mixed_mode import Narrowband
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.io import drive_convert, seeds
from hertzforge.io import setup_convert as sc

from .test_environment_ops import run
from .test_seeds import SOURCES, _mixed_tones
from .test_specify_issue import life_of

G = 9.80665
DOFS = ['1Z+', '2X+', '3Y-']
FOUR = [*DOFS, '4X+']


def issued(spec, label=None, reads=None, tones=None):
    """A project with `spec` issued as revision A, its source of `label` and `reads` its step's."""
    p = life_of(**({'label': label} if label else {}))
    if tones is not None:
        p.add('Tones', tones)
    p.add('Spec', spec)
    p.append_step('Record', 'combine', 'any.combine', {}, {}, [
        {'name': 'Flight', 'sha256': content_hash(p['Flight']), **(reads or {})}],
        [*(['Tones'] if tones is not None else []), 'Spec'])
    accept_no_check(p)
    run(p, 'project.issue_derivation', with_open=True, specification='Spec', by='A. Person')
    return p


def values(part):
    return {each['path']: each['value'] for each in part['sets']}


def carries_its_identity(p, part):
    """The seed names the specification, its content, its revision and its record."""
    origin = part['origin']
    assert (origin['object'], origin['checksum']) == ('Spec', content_hash(p['Spec']))
    assert origin['issued'] == {'environment': 'Life', 'specification': 'Spec', 'revision': 'A',
                                'record': 'Record',
                                'record_sha256': p['Record'].sha256}


# ---- what every seed carries ----------------------------------------------------------------

MARKS = {'simulated data': {'label': SIM}, 'model prediction': {'class': 'model'},
         'inherited table': {'class': 'field, table'}}


@pytest.mark.parametrize('mark', MARKS)
def test_a_seed_says_what_its_specification_rests_on(mark):
    part = seeds.seed(issued(SOURCES['random'][1](), reads=MARKS[mark]), 'Spec', 'random')
    assert part['origin']['marks'] == [mark]
    assert sum(mark.split()[-1] in note for note in part['notes']) == 1
    plain = seeds.seed(issued(SOURCES['random'][1]()), 'Spec', 'random')
    assert 'marks' not in plain['origin']


def test_a_mark_in_the_specifications_own_comment_is_carried_before_it_is_issued():
    p = life_of()
    spec = SOURCES['random'][1]()
    spec.comment = ['model prediction: a mapped field']
    p.add('Loose', spec)
    assert seeds.seed(p, 'Loose', 'random')['origin']['marks'] == ['model prediction']


def matrix(n=3, narrowbands=(), lines=None, warning=3):
    """A floor with cross terms at `n` channels, 4 Hz lines from 100 to 500 Hz."""
    f = np.arange(100.0, 501.0, 4.0) if lines is None else lines
    pairs = [(r, c) for r in range(n) for c in range(r, n)]
    level = [0.001 * (k + 1) * G ** 2 for k in range(n)]
    ordinate = np.array([np.full(f.size, level[r] if r == c else
                                 0.3 * np.sqrt(level[r] * level[c]) * np.exp(0.4j)) for r, c in pairs])
    auto = np.array([r == c for r, c in pairs])
    limits = {f'{kind}_{side}': np.where(auto[:, np.newaxis], np.real(ordinate) * 10 ** (db / 10),
                                         np.nan)
              for kind, side, db in (('warning', 'lower', -warning), ('warning', 'upper', warning),
                                     ('abort', 'lower', -6), ('abort', 'upper', 6))}
    spec = Specification(
        abscissa=f, ordinate=ordinate, response_dof=[DOFS[r] for r, _ in pairs],
        reference_dof=[DOFS[c] for _, c in pairs],
        ordinate_dim=['acceleration**2/frequency' if r == c else
                      'acceleration*acceleration/frequency' for r, c in pairs], **limits)
    if narrowbands:
        spec.narrowbands = tuple(narrowbands)
    return spec


def test_mimo_random_refuses_the_narrowbands_it_would_drop():
    p = issued(matrix(narrowbands=[Narrowband(300.0, 0.002 * G ** 2, width=20.0)]))
    with pytest.raises(seeds.SeedRefused, match='narrowbands.*MIMO Mixed Mode'):
        seeds.seed(p, 'Spec', 'mimo_random')


def test_one_band_for_alarm_and_abort_is_said_and_two_are_not():
    assert 'single_band' not in seeds.seed(issued(matrix()), 'Spec', 'mimo_random')
    assert seeds.seed(issued(matrix(warning=6)), 'Spec', 'mimo_random')['single_band'] is True


def test_a_reference_that_was_not_measured_says_what_it_is_from():
    assert 'reference_from' not in seeds.seed(issued(matrix()), 'Spec', 'mimo_random')['origin']
    p = issued(matrix(), reads={'class': 'table'})
    said = seeds.seed(p, 'Spec', 'mimo_random')['origin']['reference_from']
    assert said == 'The reference is from an inherited table, not a measurement.'
    p = life_of()
    levels = matrix()
    p.add('Levels', levels)
    run(p, 'project.reference_from_levels', source='Levels', cross='constant',
        coherence=0.3, phase_deg=0.0, derivation='Record')
    (made,) = [each['name'] for each in p['Record'].steps[-1]['produced']]
    said = seeds.seed(p, made, 'mimo_random')['origin']['reference_from']
    assert said.startswith('The reference was made from levels') and 'one coherence, 0.3' in said


@pytest.mark.parametrize('module', ['random', 'mimo_random'])
def test_the_tones_a_random_seed_leaves_out_are_said(module):
    spec = SOURCES['random'][1]() if module == 'random' else matrix()
    part = seeds.seed(issued(spec, tones=_mixed_tones()), 'Spec', module)
    assert any('this is the random alone' in note and 'Tones' in note for note in part['notes'])


# ---- MIMO Sine --------------------------------------------------------------------------------


def tones(levels=(1.0, 0.5, 2.0), phase=None, segment=(1, 2.0), extra=()):
    """A sweep with a level, a phase and bands of its own at each control."""
    level = np.tile(np.array(levels) * G, (2, 1))
    bands = {f'{kind}_{side}': level * 10 ** (db / 20) for kind, side, db in (
        ('warning', 'lower', -1.5), ('warning', 'upper', 1.5),
        ('abort', 'lower', -3), ('abort', 'upper', 4))}
    sweep = SineTone('Sweep', 0.0, [20.0, 200.0], level, [segment[0]], [segment[1]],
                     phase=None if phase is None else np.radians(phase), **bands)
    return SineSweepSpecification([sweep, *extra], DOFS[:len(levels)],
                                  ordinate_dim='acceleration', ordinate_unit='m/s**2')


def sine_back(part):
    """The specification a filled MIMO Sine setup asks for, read as the module reads it."""
    config = seeds.apply({'channels': {'controls': []}}, part['sets'] + part['protective'])
    return config, sc.specification_from_mimo_sine(
        config['channels']['controls'], config['test'], part['controls'])


def test_a_mimo_sine_seed_reads_back_as_the_issued_tone():
    p = issued(tones(phase=[[0, 90, -170], [0, 60, -120]]))
    part = seeds.seed(p, 'Spec', 'mimo_sine')
    carries_its_identity(p, part)
    config, back = sine_back(part)
    want, got = p['Spec'].tones[0], back.tones[0]
    assert list(back.response_dof) == DOFS == part['controls']
    assert config['channels']['controls'][1]['profile']['rows'][0] == {
        'freq_hz': 20.0, 'quantity': 'accel_g', 'value': pytest.approx(0.5)}
    assert config['test']['rate'] == {'law': 'log', 'oct_per_min': 2.0}
    assert config['phase_specified'] is True
    for key in ('frequency', 'amplitude', 'phase'):
        assert np.allclose(getattr(got, key), getattr(want, key), rtol=sc.TOLERANCE, atol=1e-12), key
    for key, curve in want.limits.items():
        assert np.allclose(got.limits[key], curve, rtol=1e-6), key
    # stated phases are carried, so nothing is said to be open
    assert 'findings' not in part
    # an abort band is typed by the operator, never set
    assert [each['path'] for each in part['protective']] == [
        f'channels.controls.{k}.profile.abort_db' for k in range(3)]
    assert not any('abort' in path for path in values(part))


def test_a_mimo_sine_seed_in_phase_says_that_no_phase_was_specified():
    part = seeds.seed(issued(tones()), 'Spec', 'mimo_sine')
    config, _back = sine_back(part)
    assert [each['phase'] for each in config['channels']['controls']] == [
        [{'freq_hz': 20.0, 'phase_deg': 0.0}, {'freq_hz': 200.0, 'phase_deg': 0.0}]] * 3
    (finding,) = part['findings']
    assert finding['kind'] == 'phase_open' and 'in phase' in finding['effect']
    assert any('in phase' in note for note in part['notes'])


@pytest.mark.parametrize(('module', 'spec', 'titles'), [
    ('mimo_sine', lambda: tones(), ['Phase between channels not specified']),
    ('mimo_shock', lambda: spectra(), ['Timing between channels not specified',
                                       'Limit the test does not hold']),
])
def test_the_operation_shows_what_a_seed_leaves_open(module, spec, titles):
    p = issued(spec())
    rows = run(p, f'project.issue_to_{module}', specification='Spec')[0]['rows']
    labels = [row['label'] for row in rows]
    assert [label for label in labels if label in titles] == titles
    # said once: as the finding, not again as a note
    for each in seeds.seed(p, 'Spec', module)['findings']:
        assert sum(each['effect'] in str(row['value']) for row in rows) == 1


def test_a_dwell_seeds_mimo_sine():
    dwell = SineTone.dwell('Dwell', 40.0, np.array([1.0, 2.0]) * G, 12.0)
    spec = SineSweepSpecification([dwell], DOFS[:2], ordinate_dim='acceleration',
                                  ordinate_unit='m/s**2')
    config, back = sine_back(seeds.seed(issued(spec), 'Spec', 'mimo_sine'))
    # the 12 s are held at full level, after 10 s at each of the two levels before it
    assert config['test'] == {'kind': 'dwell', 'freq_hz': 40.0, 'end': {'seconds': 32.0}}
    assert np.allclose(back.tones[0].amplitude[0], np.array([1.0, 2.0]) * G)


def test_a_dwell_seeds_sine_by_time_and_not_by_sweeps():
    dwell = SineTone.dwell('Dwell', 40.0, np.array([1.0]) * G, 12.0)
    spec = SineSweepSpecification([dwell], DOFS[:1], ordinate_dim='acceleration',
                                  ordinate_unit='m/s**2')
    filled = values(seeds.seed(issued(spec), 'Spec', 'sine'))
    assert filled['schedule.full_level'] == {'seconds': 12.0}
    assert filled['schedule.per_level'] == {'seconds': 10.0}
    assert filled['test.end'] == {'seconds': 32.0}


def test_a_stretch_of_constant_displacement_seeds_mimo_sine_as_displacement():
    """Between two rows in g the level would be read off a slope; the module has a row for it."""
    level = np.outer([0.04, 1.0, 1.0], [1.0, 2.0]) * G
    tone = SineTone('Sweep', 0.0, [10.0, 50.0, 200.0], level, [1, 1], [2.0, 2.0])
    spec = SineSweepSpecification([tone], DOFS[:2], ordinate_dim='acceleration',
                                  ordinate_unit='m/s**2')
    filled = values(seeds.seed(issued(spec), 'Spec', 'mimo_sine'))
    for k in range(2):
        rows = filled[f'channels.controls.{k}.profile.rows']
        assert [row['quantity'] for row in rows] == ['disp_pp_in', 'accel_g', 'accel_g'], rows


@pytest.mark.parametrize(('spec', 'why'), [
    (lambda: tones(levels=(1.0,)), 'one control channel.*seeds Sine'),
    (lambda: tones(extra=[SineTone.dwell('Other', 60.0, np.ones(3), 5.0)]), 'plays 2 tones at once'),
    (lambda: tones(phase=[[0, 170, 0], [0, 190, 0]]), 'passes 180 degrees'),
    (lambda: tones(phase=[[0, 0, 0], [0, 90, 0]], segment=(0, 10.0)), 'phase changes along a linear'),
])
def test_what_mimo_sine_cannot_play_is_refused(spec, why):
    with pytest.raises(seeds.SeedRefused, match=why):
        seeds.seed(issued(spec()), 'Spec', 'mimo_sine')


# ---- MIMO Shock -------------------------------------------------------------------------------


def spectra(scale=(1.0, 2.0, 0.5), warning=(-3.0, 6.0), abort=(-9.0, 9.0), per_octave=3, **over):
    """A shock response spectrum with a level of its own at each control."""
    each = [ShockSpecification.from_breakpoints(
        [200.0, 800.0], [1.5 * s, 3.0 * s], dof, per_octave=per_octave, q=25.0, ordinate_unit='g',
        warning=warning, abort=abort) for s, dof in zip(scale, FOUR, strict=False)]
    first = each[0]
    return ShockSpecification(
        first.abscissa, np.concatenate([one.ordinate for one in each]),
        response_dof=FOUR[:len(each)], ordinate_dim=['acceleration'] * len(each),
        ordinate_unit=['m/s**2'] * len(each), **{'q': first.q, 'kind': first.kind, **over},
        **{key: np.concatenate([one.limits[key] for one in each]) for key in first.limits})


def test_a_mimo_shock_seed_reads_back_as_the_issued_spectra():
    p = issued(spectra())
    part = seeds.seed(p, 'Spec', 'mimo_shock')
    carries_its_identity(p, part)
    config, want = seeds.apply({}, part['sets']), p['Spec']
    target = config['target']
    assert part['controls'] == DOFS and target['kind'] == 'srs'
    assert target['bands'] == {'f_lo_hz': pytest.approx(200.0), 'f_hi_hz': pytest.approx(800.0),
                               'q': 25.0, 'bands_per_octave': 3}
    assert target['tolerance_db'] == [pytest.approx(-3.0), pytest.approx(6.0)]
    back = sc.specification_from_mimo_shock(target, DOFS)
    assert np.allclose(back.ordinate, want.ordinate, rtol=1e-6)
    for key in ('warning_lower', 'warning_upper'):
        assert np.allclose(back.limits[key], want.limits[key], rtol=1e-4), key


def test_a_mimo_shock_seed_says_what_the_spectra_leave_open():
    part = seeds.seed(issued(spectra()), 'Spec', 'mimo_shock')
    config = seeds.apply({}, part['sets'])
    assert config['timing'] == {'mode': 'free'}
    assert {each['polarity'] for each in config['target']['controls']} == {'positive'}
    assert [each['kind'] for each in part['findings']] == ['timing_open', 'limit_not_held']
    assert 'one instant' in part['findings'][0]['effect']
    # the module's abort is a margin over a peak: the specification's band is not put there
    assert part['protective'] == [] and config['control'] == {'law': {'id': 'shape'}}
    assert '-9' in part['findings'][1]['effect'] and '9' in part['findings'][1]['effect']
    for each in part['findings']:
        assert any(each['effect'] in note for note in part['notes'])


@pytest.mark.parametrize(('spec', 'why'), [
    (lambda: spectra(scale=(1.0,)), 'one control channel.*seeds SRS'),
    (lambda: spectra(kind='primary'), 'primary SRS'),
])
def test_what_mimo_shock_cannot_play_is_refused(spec, why):
    with pytest.raises(seeds.SeedRefused, match=why):
        seeds.seed(issued(spec()), 'Spec', 'mimo_shock')


def test_mimo_shock_refuses_a_tolerance_of_its_own_at_a_control():
    spec = spectra()
    spec.limits['warning_upper'][1] *= 1.2
    with pytest.raises(seeds.SeedRefused, match='tolerance.*differs between'):
        seeds.seed(issued(spec), 'Spec', 'mimo_shock')


def test_the_targets_reach_the_top_band_the_module_judges_at():
    # the module steps its bands up by one ratio, and a line rounded short of the top one is refused
    spec = spectra(per_octave=24)
    spec.abscissa = spec.abscissa * (1 - 1e-9 * np.linspace(0, 1, len(spec.abscissa)))
    target = seeds.apply({}, seeds.seed(issued(spec), 'Spec', 'mimo_shock')['sets'])['target']
    top = 200.0
    while top < target['bands']['f_hi_hz'] / (1 + 1e-9):
        top *= 2 ** (1 / 24)
    assert target['bands']['bands_per_octave'] == 24
    assert all(each['target']['points'][-1][0] >= top for each in target['controls'])


def refused_as_not_covering(points, bands, per_octave):
    """The shock modules' own check of a target's breakpoints: their grid starts at the band's low
    end and steps up by one ratio to the first centre at or above its high end (`octave_freqs`),
    and the last breakpoint is not below that centre."""
    centre, ratio = bands['f_lo_hz'], 2.0 ** (1.0 / per_octave)
    while centre < bands['f_hi_hz'] / (1.0 + 1e-9):
        centre *= ratio
    return points[0][0] > bands['f_lo_hz'] or points[-1][0] < centre


@pytest.mark.parametrize('module', ['srs', 'mimo_shock'])
@pytest.mark.parametrize('edge', ['at', 'one below', 'one above', 'rounded down', 'rounded up'])
@pytest.mark.parametrize('sparse', [False, True])
def test_a_last_breakpoint_at_the_top_band_is_never_refused(module, edge, sparse):
    # 125 Hz stepped up four octaves in thirds comes to a rounding above 2000 Hz
    grid = [125.0]
    while len(grid) < 13:
        grid.append(grid[-1] * 2.0 ** (1.0 / 3.0))
    top = grid[-1]
    grid[-1] = {'at': top, 'one below': np.nextafter(top, 0.0), 'one above': np.nextafter(top, 1e9),
                'rounded down': top * (1 - 3e-7), 'rounded up': top * (1 + 3e-7)}[edge]
    frequency = np.array([grid[0], grid[5], grid[-1]] if sparse else grid)
    dofs = DOFS[:1] if module == 'srs' else DOFS
    spec = ShockSpecification(frequency, np.tile(np.linspace(10.0, 40.0, len(frequency)) * G,
                                                 (len(dofs), 1)), response_dof=dofs,
                              ordinate_dim='acceleration', ordinate_unit='m/s**2', q=10.0)
    config = seeds.apply({}, seeds.seed(issued(spec), 'Spec', module)['sets'])
    targets = [config['target']] if module == 'srs' else [
        each['target'] for each in config['target']['controls']]
    bands = config['bands'] if module == 'srs' else config['target']['bands']
    for target in targets:
        for per_octave in (1, 2, 3, 6, 12, 24):
            assert not refused_as_not_covering(target['points'], bands, per_octave)
        assert target['points'][-1][0] == pytest.approx(top, rel=1e-12)
        assert target['points'][-1][1] == pytest.approx(40.0)


@pytest.mark.parametrize('module', ['srs', 'mimo_shock'])
def test_a_last_breakpoint_between_bands_stays_where_it_was_issued(module):
    spec = spectra()
    spec.abscissa = spec.abscissa * np.linspace(1.0, 1.01, len(spec.abscissa))
    config = seeds.apply({}, seeds.seed(issued(spec), 'Spec', module, **(
        {'channel': DOFS[0]} if module == 'srs' else {}))['sets'])
    points = (config['target'] if module == 'srs'
              else config['target']['controls'][0]['target'])['points']
    assert points[-1][0] == spec.abscissa[-1]


# ---- MIMO Mixed Mode --------------------------------------------------------------------------


def over_the_floor(dofs=None, phase=None, second=0.5):
    """A dwell and an upward sweep, a level of their own at each control."""
    dofs = dofs or DOFS
    level = np.array([1.0, second, 2.0])[:len(dofs)] * G
    limits = {'warning_lower': 0.8, 'warning_upper': 1.25, 'abort_lower': 0.5, 'abort_upper': 2.0}
    turn = None if phase is None else np.tile(np.radians(phase), (2, 1))
    dwell = SineTone.dwell('Blade', 200.0, level, 30.0)
    sweep = SineTone('Rise', 0.0, [250.0, 400.0], np.tile(level, (2, 1)), [1], [1.5], turn,
                     **{key: np.tile(level * share, (2, 1)) for key, share in limits.items()})
    return SineSweepSpecification([dwell, sweep], dofs, ordinate_dim='acceleration',
                                  ordinate_unit='m/s**2')


def test_a_mimo_mixed_seed_reads_back_as_the_issued_floor_bands_and_tones():
    band = Narrowband(300.0, 0.002 * G ** 2, width=20.0, tolerance_db=2.0, name='Gear')
    floor = matrix(narrowbands=[band])
    floor.tone_exclusion = 9.0
    p = issued(floor, tones=over_the_floor(phase=[0, 90, -170]))
    part = seeds.seed(p, 'Spec', 'mimo_mixed')
    carries_its_identity(p, part)
    assert part['origin']['also'] == [{'object': 'Tones', 'checksum': content_hash(p['Tones'])}]
    config = seeds.apply({}, part['sets'] + part['protective'])
    assert part['controls'] == DOFS and config['exclusion_hz'] == 9.0
    back, sines = sc.specifications_from_mimo_mixed(config['reference'], config['parts'], DOFS)
    want = {(floor.response_dof[i], floor.reference_dof[i]): floor.ordinate[i]
            for i in range(floor.num_records)}
    peak = np.max(np.abs(floor.ordinate))
    assert np.allclose(back.abscissa, floor.abscissa)
    for i in range(back.num_records):
        pair = back.response_dof[i], back.reference_dof[i]
        if pair in want:
            assert np.max(np.abs(back.ordinate[i] - want[pair])) <= sc.TOLERANCE * peak, pair
    (got,) = back.narrowbands
    assert (got.center, got.width, got.tolerance_db, got.name) == (300.0, 20.0, 2.0, 'Gear')
    assert got.level == pytest.approx(band.level)
    # each plays to the end of the test, whatever its specification holds it for
    assert 'for_s' not in config['parts'][1]['body']['schedule']
    for tone, source in zip(sines.tones, p['Tones'].tones, strict=True):
        assert tone.name == source.name
        for key in ('frequency', 'amplitude', 'phase'):
            assert np.allclose(getattr(tone, key), getattr(source, key), rtol=1e-6), key
        for key, curve in source.limits.items():
            assert np.allclose(tone.limits[key], curve, rtol=1e-6), key
    assert config['parts'][0]['body'] == {'kind': 'floor', 'alarm_db': [3.0, 3.0],
                                          'abort_db': [6.0, 6.0]}
    assert [each['path'] for each in part['protective']] == ['parts.0.body.abort_db',
                                                             'parts.2.body.abort_db']


def test_the_tones_of_a_mimo_mixed_test_play_until_full_level_has_run():
    """A tone's own end counts the levels before full, so one ended by its seconds is over before
    full level: the seed ends none there, and the run ends by its time at full level."""
    part = seeds.seed(issued(matrix(), tones=over_the_floor()), 'Spec', 'mimo_mixed', tones='Tones')
    filled = values(part)
    blade, rise = (each['body']['schedule'] for each in filled['parts'][1:3])
    one_pass = 60.0 * np.log2(rise['hi_hz'] / rise['lo_hz']) / rise['rate'] \
        if rise['law'] == 'log_oct_per_min' else (rise['hi_hz'] - rise['lo_hz']) / rise['rate']
    full = filled['full_level_duration_s']
    assert 'for_s' not in blade and full >= 0.999 * one_pass
    assert rise['target']['kind'] == 'duration' and rise['target']['s'] >= full + 3600.0
    assert any('is set to' in each and "longest tone's" in each for each in part['notes'])
    assert [each['label'] for each in part['not_filled']].count('Sweep of Rise at full level') == 1
    shown = {each['label']: each['lines'] for each in seeds.shown(part)}
    assert all(', for the whole test' in line for line in shown['Tones'])


def test_a_tone_that_sweeps_down_keeps_its_direction_and_rate():
    down = SineTone('Fall', 0.0, [400.0, 250.0], np.ones((2, 3)) * G, [0], [-5.0])
    sines = SineSweepSpecification([down], DOFS, ordinate_dim='acceleration',
                                   ordinate_unit='m/s**2')
    part = seeds.seed(issued(matrix(), tones=sines), 'Spec', 'mimo_mixed')
    filled = values(part)
    schedule = filled['parts'][1]['body']['schedule']
    assert (schedule['start_hz'], schedule['direction'], schedule['rate']) == (400.0, 'down', 5.0)
    (back,) = sc.specifications_from_mimo_mixed(filled['reference'], filled['parts'], DOFS)[1].tones
    assert list(back.frequency) == [400.0, 250.0] and back.duration() == pytest.approx(30.0)


def test_a_mimo_mixed_seed_says_which_phase_and_coherence_it_wrote():
    floor = matrix(narrowbands=[Narrowband(300.0, 0.002 * G ** 2, width=20.0, name='Gear')])
    part = seeds.seed(issued(floor, tones=over_the_floor()), 'Spec', 'mimo_mixed')
    parts = values(part)['parts']
    assert [each['body']['phase_deg'] for each in parts if each['body']['kind'] == 'tone'] \
        == [[0.0, 0.0, 0.0]] * 2
    assert parts[-1]['body']['statement']['coherence'] == 0.0
    phase, coherence = part['findings']
    assert phase['kind'] == 'phase_open' and 'Blade, Rise' in phase['effect']
    assert coherence['kind'] == 'coherence_open' and 'Gear' in coherence['effect']
    for each in part['findings']:
        assert any(each['effect'] in note for note in part['notes'])


@pytest.mark.parametrize(('floor', 'sines', 'why'), [
    (lambda: SOURCES['random'][1](), None, 'no cross term.*seeds Mixed Mode'),
    (matrix, lambda: over_the_floor(['1Z+', '2X+', '4Z+']), 'each control needs its own'),
    (lambda: matrix(narrowbands=[Narrowband(200.0, 0.02, width=9.0, sweep_to=300.0, rate=2.0)]),
     None, 'sweeps back and forth'),
])
def test_what_mimo_mixed_cannot_play_is_refused(floor, sines, why):
    p = issued(floor(), tones=sines and sines())
    with pytest.raises(seeds.SeedRefused, match=why):
        seeds.seed(p, 'Spec', 'mimo_mixed')


# ---- MIMO TWR ---------------------------------------------------------------------------------

TWR_FS = 4096.0


def waveforms(peaks=(2.0, 1.0, 3.0), rest=True, **over):
    """A burst at rest at both ends, of its own size and delay at each control."""
    t = np.arange(1024) / TWR_FS
    rows = []
    for k, peak in enumerate(peaks):
        envelope = np.sin(np.pi * np.clip((t - 0.02 * (k + 1)) / 0.12, 0, 1)) ** 2
        rows.append(peak * G * (envelope if rest else 1.0) * np.cos(2 * np.pi * 60 * t))
    given = {'response_dof': FOUR[:len(peaks)], 'ordinate_dim': ['acceleration'] * len(peaks),
             'ordinate_unit': ['m/s**2'] * len(peaks), **over}
    return TransientSpecification(t, np.array(rows), **given)


def reference_of(part):
    (stored,) = part['imports']
    assert (stored['method'], stored['set']) == ('mimo_twr.reference.import', 'reference.sha256')
    return drive_convert.read_reference(stored['params']['path'])


def test_a_mimo_twr_seed_reads_back_as_the_issued_waveforms():
    p = issued(waveforms())
    part = seeds.seed(p, 'Spec', 'mimo_twr')
    carries_its_identity(p, part)
    held, filled = reference_of(part), values(part)
    assert part['controls'] == DOFS and filled['fs_hz'] == TWR_FS
    # each control plays the column of its own channel, and the draft keeps its channels
    assert filled['reference.columns'] == [
        {'column': dof, 'channel': str(k)} for k, dof in enumerate(DOFS, 1)]
    assert held.names == DOFS
    assert held.units == ['g'] * 3 and held.rate_hz == TWR_FS
    want = p['Spec'].ordinate.T / G
    assert np.max(np.abs(held.values - want)) <= 1e-6 * np.max(np.abs(want))
    # the conversion is recorded, and so is what a waveform does not say
    assert any('exactly to g from the SI' in note for note in part['notes'])
    assert any('no tolerance' in note for note in part['notes'])


def test_a_mimo_twr_seed_in_the_specifications_own_unit_is_not_converted():
    part = seeds.seed(issued(waveforms()), 'Spec', 'mimo_twr', units='m/s^2')
    held = reference_of(part)
    assert held.units == ['m/s^2'] * 3
    assert np.max(np.abs(held.values - waveforms().ordinate.T)) <= 1e-5 * G


@pytest.mark.parametrize(('spec', 'units', 'why'), [
    (lambda: waveforms(peaks=(1.0,)), None, 'one control channel.*seeds TWR'),
    (lambda: waveforms(rest=False), None, 'not at rest'),
    (lambda: waveforms(response_dof=['1Z+', '1Z+', '2X+']), None, 'listed more than once'),
    (waveforms, 'V', r'is of acceleration, and the control channel is in V'),
])
def test_what_mimo_twr_cannot_play_is_refused(spec, units, why):
    with pytest.raises(seeds.SeedRefused, match=why):
        seeds.seed(issued(spec()), 'Spec', 'mimo_twr', units=units)


def test_a_look_at_a_mimo_twr_seed_leaves_nothing_among_the_temporary_files(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    p = issued(waveforms())
    run(p, 'project.issue_to_mimo_twr', specification='Spec')
    with pytest.raises(seeds.SeedRefused):
        seeds.seed(issued(waveforms(rest=False)), 'Spec', 'mimo_twr')
    assert os.listdir(tmp_path) == []


# ---- Playback ---------------------------------------------------------------------------------


@pytest.mark.parametrize(('module', 'held'), [
    ('twr', {'prep.detrend': 'none', 'prep.highpass_hz': None, 'prep.taper_frac': None}),
    ('mimo_twr', {'conditioning.remove_mean': False, 'conditioning.highpass_hz': None,
                  'conditioning.fix_ends': False})])
def test_a_waveform_the_specification_prepared_is_not_prepared_again(module, held):
    plain = seeds.seed(issued(waveforms()), 'Spec', module)
    assert 'prepared' not in plain and not set(held) & set(values(plain))
    raw = waveforms(rest=False)
    p = life_of()
    p.add('Raw', TimeHistory(raw.abscissa, raw.ordinate, **raw.record_fields()))
    run(p, 'project.replication_reference', source='Raw', high_pass=5.0, remove_mean=True,
        derivation='Record')
    (made,) = [each['name'] for each in p['Record'].steps[-1]['produced']]
    part = seeds.seed(p, made, module)
    said = '; '.join(part['prepared'])
    assert all(each in said for each in ('mean removed', 'filtered at 5 Hz', 'tapered over'))
    assert {path: values(part)[path] for path in held} == held
    # and what TWR's own high-pass does to the other is not left unsaid
    if module == 'twr':
        assert any('drift high-pass, 5 Hz' in note for note in plain['notes'])
        assert not any('drift high-pass' in note for note in part['notes'])


def drives(rest=True):
    made = waveforms(peaks=(0.05, 0.1), response_dof=['Drive 1', 'Drive 2'],
                     ordinate_dim=['voltage'] * 2, ordinate_unit=['V'] * 2)
    # the bursts start and end at zero volts either way; what they leave behind is a displacement
    if rest:
        made.ordinate = np.array([drive_convert.put_at_rest(row, 1 / TWR_FS)[0]
                                  for row in made.ordinate])
    return made


def test_playback_refuses_an_acceleration_and_says_what_it_plays():
    with pytest.raises(seeds.SeedRefused, match='plays a drive in volts.*seeds MIMO TWR'):
        seeds.seed(issued(waveforms()), 'Spec', 'playback')
    with pytest.raises(seeds.SeedRefused, match='plays a drive in volts.*seeds TWR'):
        seeds.seed(issued(waveforms(peaks=(1.0,))), 'Spec', 'playback')


def test_a_playback_seed_asks_for_the_issued_drives_as_a_drive_file(tmp_path):
    from hertzforge.service import drive_files

    p = issued(drives())
    part = seeds.seed(p, 'Spec', 'playback')
    carries_its_identity(p, part)
    # nothing is written until the draft takes the seed, and the output, its ceiling and the
    # level are the operator's
    (stored,) = part['imports']
    assert (stored['service'], stored['method'], stored['set']) == ('analysis', 'drive.convert',
                                                                    'drive')
    assert [each['path'] for each in part['sets']] == ['title', 'specification.document']
    assert part['protective'] == []
    assert any('ceiling' in note and 'level' in note for note in part['notes'])
    made = drive_files.request('drive.convert', {**stored['params'], 'out': str(tmp_path / 'd')}, p)
    held = drive_convert.read(made['folder'])
    assert held.names == ['Drive 1', 'Drive 2'] and held.rate_hz == TWR_FS
    want = p['Spec'].ordinate.T
    assert np.max(np.abs(held.values - want)) <= 1e-6 * np.max(np.abs(want))


def test_a_playback_seed_says_when_its_ends_are_not_at_rest():
    part = seeds.seed(issued(drives(rest=False)), 'Spec', 'playback')
    assert any('not at rest' in note for note in part['notes'])
    assert not any('not at rest' in note
                   for note in seeds.seed(issued(drives()), 'Spec', 'playback')['notes'])


# ---- the lines a module runs -----------------------------------------------------------------


def uneven():
    """Lines that end at 538 Hz, 2 Hz apart: 270 of them, so no frame of a power of two ends
    there."""
    return matrix(lines=np.arange(0.0, 539.0, 2.0)[50:])


def packed(part, k):
    """The Hermitian matrix of the filled reference at line `k`."""
    ref = values(part)['reference']
    n = ref['n']
    at = [(r, c) for r in range(n) for c in range(r, n)]
    out = np.zeros((n, n), dtype=complex)
    for j, (r, c) in enumerate(at):
        z = ref['re'][k * len(at) + j] + 1j * ref['im'][k * len(at) + j]
        out[r, c], out[c, r] = z, np.conj(z)
    return ref['freqs_hz'][k], out


def test_a_matrix_no_frame_ends_at_is_offered_lines_that_change_nothing():
    p = issued(uneven())
    part = seeds.seed(p, 'Spec', 'mimo_random')
    assert 'estimation.n_pts' not in values(part) and part['lines']['as_specified'] is False
    offer = part['lines']['offer']
    # 2 Hz lines, a power of two, 538 Hz within 0.4 of the rate: 1024 points at 2048 Hz
    assert (offer['fs_hz'], offer['n_pts'], offer['df_hz']) == (2048.0, 1024, 2.0)
    assert offer['largest_change_db'] == 0.0 and offer['largest_coherence_change'] == 0.0
    taken = seeds.seed(p, 'Spec', 'mimo_random', lines={'fs_hz': 2048.0, 'n_pts': 1024})
    assert values(taken)['estimation.fs_hz'] == 2048.0
    assert values(taken)['estimation.n_pts'] == 1024
    assert values(taken)['reference']['freqs_hz'] == values(part)['reference']['freqs_hz']
    assert np.allclose(values(taken)['reference']['re'], values(part)['reference']['re'])
    assert taken['origin']['on_lines']['df_hz'] == 2.0
    assert any('by interpolation' in note for note in taken['notes'])


def test_a_matrix_on_other_lines_states_the_largest_change_and_stays_a_spectral_matrix():
    """A peak of four times the level on one line at 300 Hz, read on lines 8 Hz apart (296, 304):
    both hold the level about it, so what is read back at 300 Hz is a quarter: -6.02 dB."""
    spec = matrix(lines=np.arange(100.0, 501.0, 2.0))
    k = int(np.flatnonzero(spec.abscissa == 300.0)[0])
    spec.ordinate[:, k] *= 4.0
    for curve in spec.limits.values():
        curve[:, k] *= 4.0
    p = issued(spec)
    part = seeds.seed(p, 'Spec', 'mimo_random', lines={'fs_hz': 2048.0, 'n_pts': 256})
    change = part['origin']['on_lines']
    assert change['largest_change_db'] == pytest.approx(-20 * np.log10(2), abs=1e-9)
    assert change['at_hz'] == 300.0 and change['band_hz'] == [104.0, 496.0]
    assert change['largest_coherence_change'] == 0.0
    f, got = packed(part, 0)
    assert f == 104.0
    assert np.allclose(np.real(np.diag(got)), [0.001, 0.002, 0.003])
    assert np.linalg.eigvalsh(got).min() > 0
    # the coherence of the matrix it came from, 0.3 squared
    assert abs(got[0, 1]) ** 2 / (got[0, 0] * got[1, 1]).real == pytest.approx(0.09)
    assert [each['value'] for each in part['protective']] == [[6.0, 6.0]] * 3
    assert any('-6 dB, at 300 Hz' in note for note in part['notes'])


def test_lines_the_tones_cannot_be_kept_clear_on_are_said_to_need_typing():
    p = issued(uneven(), tones=tones(levels=(1.0, 0.5, 2.0)))
    (said,) = seeds.seed(p, 'Spec', 'mimo_mixed', tones='Tones')['needs']
    assert '2 Hz apart' in said and 'no more than 1 Hz apart' in said
    chosen = seeds.seed(p, 'Spec', 'mimo_mixed', tones='Tones',
                        lines={'fs_hz': 2048.0, 'n_pts': 1024})
    assert 'needs' not in chosen


@pytest.mark.parametrize(('lines', 'why'), [
    ({'fs_hz': 2048.0, 'n_pts': 1000}, 'not a power of two'),
    ({'fs_hz': 1024.0, 'n_pts': 512}, 'holds lines up to 400 Hz'),
    ({'fs_hz': 4096.0, 'n_pts': 64}, 'use a longer frame'),
    ({'fs_hz': 128.0, 'n_pts': 64}, 'outside the 256 to'),
])
def test_lines_that_cannot_hold_a_matrix_are_refused(lines, why):
    with pytest.raises(seeds.SeedRefused, match=why):
        seeds.seed(issued(uneven()), 'Spec', 'mimo_random', lines=lines)


def test_the_operation_offers_the_lines_and_takes_them():
    p = issued(uneven())
    rows = {row['label']: row['value'] for row in run(
        p, 'project.issue_to_mimo_random', specification='Spec')[0]['rows']}
    assert '2048 Hz and 1024 points' in rows['Lines']
    taken = run(p, 'project.issue_to_mimo_random', specification='Spec', rate_hz=2048.0,
                frame_points=1024)
    assert 'by interpolation' in str(taken[0]['rows'])
    with pytest.raises(Exception, match='go together'):
        run(p, 'project.issue_to_mimo_random', specification='Spec', rate_hz=2048.0)


# ---- the channel table a seed fills ----------------------------------------------------------


def station(*rows):
    """Rows of the control service's table: (index, role, description, node, direction)."""
    from hertzforge.io.seed_table import NEW_ROW

    return [{'index': i, 'role': role, 'description': words, 'units': 'V' if role == 'drive' else 'g',
             **NEW_ROW, 'sensitivity_mv_per_eu': 10.0 + i,
             **({'node': node, 'direction': way} if node else {})}
            for i, role, words, node, way in rows]


@pytest.mark.parametrize('module', ['mimo_random', 'mimo_sine'])
def test_a_seed_fills_a_control_row_for_each_control(module):
    p = issued(matrix() if module == 'mimo_random' else tones())
    now = station((1, 'control', 'Table', None, ''), (2, 'monitor', 'Tip', 3, 'Y-'),
                  (3, 'monitor', ' 2x+ ', None, ''), (7, 'drive', 'Shaker', None, ''))
    found = seeds.seed(p, 'Spec', module, table=now)['channel_table']
    assert found['controls'] == [{'control': '1Z+', 'channel': 8, 'matched': None},
                                 {'control': '2X+', 'channel': 3, 'matched': 'name'},
                                 {'control': '3Y-', 'channel': 2, 'matched': 'dof'}]
    rows = {row['index']: row for row in found['rows']}
    assert [rows[k]['role'] for k in (1, 2, 3, 7, 8)] == [
        'monitor', 'control', 'control', 'drive', 'control']
    # what the station holds of an input it matched is kept
    assert rows[3]['sensitivity_mv_per_eu'] == 13.0 and rows[2]['description'] == 'Tip'
    assert (rows[8]['node'], rows[8]['direction'], rows[8]['physical']) == (1, 'Z+', None)
    assert found['turned_monitor'] == [1]
    (missing,) = found['unmatched']
    assert missing['control'] == '1Z+' and 'no input is at 1Z+' in missing['why']
    assert 'channel 8' in missing['how']
    assert now[0]['role'] == 'control', 'the rows sent are not changed'


def test_a_control_is_matched_by_what_a_channel_table_of_the_project_calls_it():
    from hertzforge.io.run_convert import channel_table_from_rows

    p = issued(matrix())
    p.add('Field Table', channel_table_from_rows(station((1, 'monitor', 'Bracket', 1, 'Z+'))))
    found = seeds.seed(p, 'Spec', 'mimo_random', table=station(
        (4, 'monitor', 'bracket', None, '')))['channel_table']
    assert found['controls'][0] == {'control': '1Z+', 'channel': 4, 'matched': 'name'}
    two = seeds.seed(p, 'Spec', 'mimo_random', table=station(
        (4, 'monitor', 'bracket', None, ''), (5, 'monitor', 'Bracket', None, '')))['channel_table']
    assert two['controls'][0]['matched'] is None and '2 inputs are called' in two['unmatched'][0]['why']


def test_the_seed_verb_takes_the_stations_rows_and_answers_in_the_display_units(validate):
    from hertzforge.service import display_units, projects
    from hertzforge.service.protocol import ProtocolError

    state = projects.OpenProject(issued(uneven()))
    asked = {'name': 'Spec', 'module': 'mimo_random', 'lines': {'fs_hz': 2048, 'n_pts': 1024},
             'table': station((1, 'control', '1Z+', None, ''))}
    validate(asked, 'projectSeedParams')
    answer = display_units.running_in('m-kg-N-s', projects.seed, state, asked)
    validate(answer, 'projectSeedResult')
    assert answer['entry_units']['mass']['unit'] == 'kg'
    assert answer['entry_units']['mass']['to_wire'] == pytest.approx(1 / 0.45359237)
    assert answer['entry_units']['length']['to_wire'] == pytest.approx(1 / 0.0254)
    for bad in ({'lines': {'fs_hz': 2048}}, {'lines': {'fs_hz': 2048, 'n_pts': 10.5}},
                {'table': [{'index': 1}]}):
        with pytest.raises(ProtocolError, match='project.seed'):
            projects.seed(state, {**asked, **bad})


# ---- a TWR setup that stands by itself --------------------------------------------------------


def _waveform_at(rate, *tones, seconds=4.0):
    """An issued replication of these tones, Hz, at rest at both ends."""
    t = np.arange(round(rate * seconds)) / rate
    values = np.hanning(len(t)) * sum(np.sin(2.0 * np.pi * f * t) for f in tones) * 9.80665
    return TransientSpecification(t, values[np.newaxis], response_dof=['1Z+'],
                                  ordinate_dim=['acceleration'], ordinate_unit=['m/s**2'])


def _twr_seed(rate, *tones):
    found = seeds.seed(issued(_waveform_at(rate, *tones)), 'Spec', 'twr')
    return found, {each['path']: each['value'] for each in found['sets']}


@pytest.mark.parametrize('rate, tones', [
    (2048.0, (30.0, 480.0)), (2048.0, (8.0, 1000.0)), (4096.0, (18.0, 1500.0)),
    (51200.0, (20.0, 9000.0)), (1000.0, (12.0, 470.0)), (400.0, (12.0, 190.0))])
def test_a_twr_seed_sets_a_rate_bands_and_a_block_that_the_control_service_takes(rate, tones):
    # the checks of `twr/config.rs`: both bands under half the rate, the correction inside the
    # identification, the high-pass under the correction, and two blocks in the identification
    found, sets = _twr_seed(rate, *tones)
    fs = sets['acquisition.fs_hz'] or rate
    band, known = sets['correction.band_hz'], sets['identification.band_hz']
    assert 1000.0 <= fs and (fs / rate).is_integer()
    assert 0.0 < known[0] <= band[0] < min(tones) and max(tones) < band[1] <= known[1] < rate / 2
    # the draft's own high-pass, 5 Hz unless a person typed another, is never set over the waveform
    assert 'prep.highpass_hz' not in sets and 5.0 <= band[0]
    assert sets['identification.duration_s'] * fs >= 2 * sets['identification.nfft']
    assert not found.get('findings')


def test_a_waveform_faster_than_twr_runs_is_refused_with_both_rates_and_what_to_do():
    p = issued(_waveform_at(250000.0, 100.0, seconds=0.1))
    with pytest.raises(seeds.SeedRefused, match='250000 Hz.*204800 Hz.*Replication Reference'):
        seeds.seed(p, 'Spec', 'twr')
    (offer,) = [each for each in seeds.offers(p, 'twr') if each['name'] == 'Spec']
    assert 'sampled at 250000 Hz' in offer['refused']


def test_a_waveform_with_content_twr_takes_out_says_so_with_the_error_it_leaves():
    found, sets = _twr_seed(2048.0, 2.0, 100.0)
    assert sets['correction.band_hz'][0] == 5.0
    (said,) = [each for each in found['findings'] if each['kind'] == 'waveform_outside_band']
    assert 'an error of 70' in said['effect'] and 'high-pass at 5 Hz' in said['effect']
