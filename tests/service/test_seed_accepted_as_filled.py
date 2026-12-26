"""A several-shaker seed fills a setup its module takes as it is: the schedule holds the
specification's time, the law is one for its target, the lines suit its tones, the record holds its
pulse, a control keeps its DOF, and what was issued is called by its name and revision."""

import re

import numpy as np
import pytest

from hertzforge.core.data import ShockSpecification
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.io import seed_table, seeds, shock_record

from .test_seed_states_the_run import filled, stated
from .test_seeds_shakers import DOFS, G, issued, matrix, over_the_floor, spectra, values
from .test_specify_issue import run


def shock(low, high, per_octave=6, controls=3):
    """A flat requirement from `low` to `high` Hz at several controls."""
    one = ShockSpecification.from_breakpoints([low, high], [2.0, 2.0], DOFS[0],
                                              per_octave=per_octave, q=10.0, ordinate_unit='g',
                                              warning=(-3.0, 3.0))
    return ShockSpecification(
        one.abscissa, np.tile(one.ordinate, (controls, 1)), response_dof=DOFS[:controls],
        ordinate_dim=['acceleration'] * controls, ordinate_unit=['m/s**2'] * controls, q=10.0,
        **{key: np.tile(one.limits[key], (controls, 1)) for key in one.limits})


# ---- the time at full level -------------------------------------------------------------------

def dwell(seconds=40.0):
    return SineSweepSpecification(
        [SineTone.dwell('Rotor', 62.0, np.array([1.0, 2.0]) * G, seconds)], DOFS[:2],
        ordinate_dim='acceleration', ordinate_unit='m/s**2')


def test_a_dwell_at_several_controls_is_held_at_full_level_for_its_specifications_time():
    config = seeds.apply({'channels': {'controls': []}, 'schedule': {
        'levels_db': [-12, -6, 0], 'per_level': {'sweeps': 1}, 'full_level': {'sweeps': 2}}},
        seeds.seed(issued(dwell()), 'Spec', 'mimo_sine')['sets'])
    schedule = config['schedule']
    assert schedule['full_level'] == {'seconds': 40.0}
    assert set(schedule['per_level']) == {'seconds'}
    # and the test is not over before the schedule is
    before = (len(schedule['levels_db']) - 1) * schedule['per_level']['seconds']
    assert config['test']['end'] == {'seconds': before + 40.0}


def test_the_sweeps_of_several_controls_are_those_at_full_level():
    p, name = stated('mimo_sine', quality={'sweep': {'sweeps': 3, 'direction': 'both'}})
    _part, sets = filled(p, name, 'mimo_sine')
    assert sets['schedule.full_level'] == {'sweeps': 3}
    assert sets['schedule.per_level'] == {'sweeps': 1}
    assert sets['test.end'] == {'sweeps': 2 + 3}


def test_the_time_on_test_is_the_full_level_of_mimo_mixed_mode():
    p, name = stated('mimo_mixed', {'test_duration': 90.0})
    part, sets = filled(p, name, 'mimo_mixed')
    assert sets['full_level_duration_s'] == 90.0
    assert not any(each['label'] == 'Time on test' for each in part['not_filled'])


# ---- the law, the lines and the record --------------------------------------------------------

def test_a_response_spectrum_brings_the_law_that_corrects_one():
    part = seeds.seed(issued(spectra()), 'Spec', 'mimo_shock')
    assert values(part)['control.law'] == {'id': 'shape'}
    assert any('control law is set to "shape"' in note for note in part['notes'])


@pytest.mark.parametrize('spacing', [1.0, 2.0, 4.0])
def test_what_is_kept_clear_about_a_tone_is_at_least_two_lines(spacing):
    floor = matrix(lines=spacing * np.arange(16, 1025))
    part = seeds.seed(issued(floor, tones=over_the_floor()), 'Spec', 'mimo_mixed', tones='Tones')
    sets = values(part)
    lines = sets['estimation.fs_hz'] / sets['estimation.n_pts']
    # the module's own is 2 Hz each side where the setup does not say
    assert lines <= sets.get('exclusion_hz', 2.0) / 2.0 + 1e-9
    assert ('exclusion_hz' in sets) == (spacing > 1.0)
    assert any('kept clear about a tone' in note for note in part['notes']) == (spacing > 1.0)


def test_a_floor_without_tones_keeps_nothing_clear():
    part = seeds.seed(issued(matrix()), 'Spec', 'mimo_random')
    assert 'exclusion_hz' not in values(part)


def test_the_length_of_a_pulse_is_the_control_services():
    """Three wavelets of five half cycles one after another, and four periods of the lowest."""
    at = shock_record.centres({'f_lo_hz': 100.0, 'f_hi_hz': 400.0, 'bands_per_octave': 1})
    assert at == pytest.approx([100.0, 200.0, 400.0])
    assert shock_record.seconds(at) == pytest.approx(2.5 / 100 + 2.5 / 200 + 2.5 / 400 + 4 / 100)


def test_a_low_spectrum_brings_a_sample_rate_whose_record_holds_it():
    part = seeds.seed(issued(shock(40.0, 1000.0, per_octave=3)), 'Spec', 'mimo_shock')
    rate = values(part)['acquisition.fs_hz']
    bands = values(part)['target']['bands']
    assert 5.0 * 1000.0 <= rate < shock_record.DEFAULT_RATE
    assert shock_record.holds(shock_record.centres(bands), rate)
    assert not any(each['kind'] == 'shock_record_too_long' for each in part['findings'])
    assert 'acquisition.fs_hz' not in values(seeds.seed(issued(spectra()), 'Spec', 'mimo_shock'))


def test_a_spectrum_no_record_holds_is_said_before_the_seed_is_taken():
    part = seeds.seed(issued(shock(6.96, 2000.0)), 'Spec', 'mimo_shock')
    (found,) = [each for each in part['findings'] if each['kind'] == 'shock_record_too_long']
    assert found['person_only'] and found['severity'] == 'blocks'
    assert '6.96 Hz' in found['effect'] and '16384 samples' in found['effect']
    assert {'raise_lowest', 'lower_highest'} <= set(found['actions'])
    # held from the frequency it says, at the rate it says
    facts = found['details']['facts']
    assert not shock_record.too_long(shock(facts['held_from_hz'] * 1.001, 2000.0))
    said = re.search(r'held from ([\d.]+) Hz up: shape it from there, with the upper end of the '
                     r'band left as it is', found['effect'])
    assert not shock_record.too_long(shock(float(said[1]), 2000.0)), 'also as it is said'


def test_one_control_or_a_high_spectrum_has_no_such_finding():
    assert shock_record.too_long(shock(6.96, 2000.0, controls=1)) == []
    assert shock_record.too_long(shock(200.0, 2000.0)) == []


@pytest.mark.parametrize('module', ['mimo_random', 'mimo_mixed'])
def test_lines_at_the_noise_of_the_record_are_said_before_a_random_seed_is_taken(module):
    def lowered(db):
        spec = matrix()
        low = np.asarray(spec.abscissa) <= spec.abscissa[5]
        for held in (spec.ordinate, *(getattr(spec, 'limits', None) or {}).values()):
            held[:, low] *= 10.0 ** (-db / 10.0)        # the bands go down with the level
        tones = {'tones': over_the_floor()} if module == 'mimo_mixed' else {}
        part = seeds.seed(issued(spec, **tones), 'Spec', module,
                          **({'tones': 'Tones'} if tones else {}))
        return spec, [each for each in part.get('findings', ())
                      if each['kind'] == 'levels_at_noise'], part

    spec, (found,), part = lowered(75.0)
    assert found['severity'] == 'look' and not found['person_only']
    assert found['bands'][0][0] == pytest.approx(spec.abscissa[0])
    assert found['bands'][0][1] == pytest.approx(spec.abscissa[5])
    assert found['default_action'] == 'narrow_the_band'
    assert any('likely the noise of the record' in note for note in part['notes'])
    assert lowered(40.0)[1] == []


# ---- a control's DOF ---------------------------------------------------------------------------

def test_a_control_matched_by_name_keeps_its_node_and_direction():
    station = [{'index': k + 1, 'role': 'control', 'units': 'g', 'enabled': True, 'node': k + 1,
                'description': dof} for k, dof in enumerate(['101Z+', '102Z', '103X-'])]
    table = seed_table.filled({}, ['101Z+', '102Z', '103X-'], 'g', station)
    assert [each['matched'] for each in table['controls']] == ['name'] * 3
    assert [(row['node'], row['direction']) for row in table['rows']] == [
        (101, 'Z+'), (102, 'Z+'), (103, 'X-')]


# ---- what it is called -------------------------------------------------------------------------

def renamed():
    p = issued(matrix())
    p['Life'].specifications[0]['name'] = 'Gust Waveform'
    return p


def test_a_seed_and_its_list_name_what_was_issued_and_its_revision():
    p = renamed()
    part = seeds.seed(p, 'Spec', 'mimo_random')
    assert part['origin']['standing'] == {
        'state': 'issued',
        'words': 'Setup seeded from "Gust Waveform", revision A, as issued.'}
    assert part['origin']['issued']['specification'] == 'Gust Waveform'
    (offer,) = [each for each in seeds.offers(p, 'mimo_random') if each['name'] == 'Spec']
    assert (offer['issued']['specification'], offer['issued']['revision']) == ('Gust Waveform', 'A')
    assert offer['issued']['label'].startswith('Gust Waveform, revision A, ')
    title = [row['value'] for row in run(p, 'project.issue_to_mimo_random', specification='Spec')[0]
             ['rows']]
    assert any('Gust Waveform' in str(value) for value in title)
