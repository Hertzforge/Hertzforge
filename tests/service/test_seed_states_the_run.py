"""A seed sets how long and how often the test runs where its specification says it, and names
what it leaves as the draft has it."""

import numpy as np
import pytest

from hertzforge.core.data import HARDWARE, TimeHistory
from hertzforge.core.derivation import open_findings
from hertzforge.io import seeds
from hertzforge.io import setup_convert as sc
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError

from .specify_states import state
from .test_seeds import MODULES, SOURCES
from .test_specify_issue import issued_from, life_of, run
from .test_specify_shock import made_by, service
from .test_specify_shock_words import GIVEN

#: where each module keeps the time or the count at full level
AT_FULL = {'random': 'schedule.full_level_s', 'mixed': 'schedule.full_level_s',
           'mimo_random': 'schedule.full_level_s', 'srs': 'schedule.pulses',
           'classical_shock': 'schedule.pulses', 'mimo_shock': 'schedule.full_level_pulses'}


def stated(module, params=None, quality=None):
    """The module's source, made by a step of a derivation that states these."""
    p = life_of()
    name, make = SOURCES[module]
    p.add(name, make())
    p.append_step('Record', 'combine', 'any.combine', params or {},
                  {key: {'by': 'person'} for key in params or {}}, ['Flight'], [name],
                  quality=[{'record': 'Flight', **(quality or {})}])
    return p, name


def filled(p, name, module):
    part = seeds.seed(p, name, module)
    seeds.discard(part)
    return part, {each['path']: each['value'] for each in part['sets']}


@pytest.mark.parametrize('module', ['random', 'mixed', 'mimo_random'])
def test_the_time_on_test_is_the_time_at_full_level(module):
    p, name = stated(module, {'test_duration': 120.0})
    part, sets = filled(p, name, module)
    assert sets['schedule.full_level_s'] == 120.0
    assert sets['title'] == f'{name}, not issued'
    assert not any(each['label'] == 'Time at full level' for each in part['not_filled'])
    assert {'path': 'schedule.full_level_s', 'label': 'Time at full level',
            'lines': ['120 s']} in seeds.shown(part)


@pytest.mark.parametrize('seconds', [120.0, None])
def test_the_tones_of_a_mixed_test_play_until_full_level_has_run(seconds):
    """A tone that ends by its own seconds is over during the levels before full, and the run with
    it: the tones have no end of their own, and full level lasts what the specification says."""
    from .test_seeds import _mixed_tones

    p, name = stated('mixed', {'test_duration': seconds} if seconds else None)
    p.add('Tones', _mixed_tones())
    part = seeds.seed(p, name, 'mixed', tones='Tones')
    sets = {each['path']: each['value'] for each in part['sets']}
    tones = [each for each in sets['parts'] if each['kind'] == 'tone']
    assert tones and not any('end' in each['schedule'] for each in tones)
    assert sets['schedule.full_level_s'] == (seconds or 4.0)
    said = ' '.join(part['notes'])
    if seconds:
        assert 'plays to the end of the test, 120 s at full level' in said
        assert 'Blade 4 s' in said
    else:
        assert 'set to 4 s, its longest tone\'s' in said
    shown = {each['label']: each['lines'] for each in seeds.shown(part)}
    assert shown['Time at full level'] == [f'{seconds or 4.0:g} s']
    assert shown['Tones'][0].startswith('Blade: 0.5 g at 200 Hz, for the whole test')


def test_a_swept_tone_full_level_may_not_see_the_whole_of_is_named():
    from hertzforge.core.mixed_mode import Tone
    from hertzforge.core.sine import SineSweepSpecification
    from hertzforge.io.setup_convert import G

    p, name = stated('mixed', {'test_duration': 30.0})
    p.add('Tones', SineSweepSpecification(
        [Tone(200.0, 0.5 * G, sweep_to=220.0, rate=1.0, name='Blade').sine_tone(20.0, 1)],
        ['1Z+'], ordinate_dim='acceleration', ordinate_unit='m/s**2'))
    part = seeds.seed(p, name, 'mixed', tones='Tones')
    (line,) = [each for each in part['not_filled'] if each['label'] == 'Sweep of Blade at full level']
    assert line['lines'] == ['One pass takes 20 s, and full level lasts 30 s']


def test_a_floor_is_its_points_and_its_bands_are_lines_of_their_own():
    p, name = stated('mixed')
    part, sets = filled(p, name, 'mixed')
    shown = {each['label']: each['lines'] for each in seeds.shown(part)}
    assert len(shown['Floor']) == len(sets['parts'][0]['breakpoints'])
    assert shown['Floor alarm band'] == ['3 dB below, 3 dB above']


@pytest.mark.parametrize('value, plain', [
    (2.000265, 2.0), (11.0003, 11.0), (97.0001, 97.0), (409.995, 410.0), (1.59972, 1.6),
    (1234.5, 1234.5), (0.35614, 0.3561), (20.125, 20.125)])
def test_a_number_read_from_a_record_is_written_as_a_person_types_it(value, plain):
    assert seeds._plain(value) == plain


def test_a_shock_seed_says_the_volts_are_not_known_yet():
    for module in ('srs', 'classical_shock'):
        part, _sets = filled(*stated(module), module)
        (line,) = [each for each in part['not_filled'] if each['label'] == 'Drive in volts']
        assert 'against your drive abort' in line['why']


@pytest.mark.parametrize('low, block', [(200.0, 1024), (100.0, 1024), (40.0, 4096), (20.0, 8192),
                                        (5.0, 8192)])
def test_the_identification_of_an_srs_seed_reaches_its_lowest_band(low, block):
    from hertzforge.core.data import ShockSpecification

    p = life_of()
    p.add('Shock', ShockSpecification([low, 2000.0], [[10.0, 100.0]], q=10.0,
                                      response_dof=['1Z+'], ordinate_dim=['acceleration']))
    part = seeds.seed(p, 'Shock', 'srs')
    assert {each['path']: each['value'] for each in part['sets']}['identification.nfft'] == block


@pytest.mark.parametrize('module', ['srs', 'classical_shock', 'mimo_shock'])
def test_the_shocks_to_run_are_the_pulses_at_full_level(module):
    p, name = stated(module, quality={'shocks_to_run': {'count': 6, 'directions': 'both'}})
    part, sets = filled(p, name, module)
    if module == 'mimo_shock':
        assert sets['schedule.full_level_pulses'] == 6
    else:
        assert sets['schedule.levels_db'][-1] == 0 and sets['schedule.pulses'][-1] == 6
        assert len(sets['schedule.pulses']) == len(sets['schedule.levels_db'])
        assert sets['schedule.max_pulses_per_level'] >= 6
    # the module fires one way at a time
    (way,) = [each for each in part['not_filled'] if each['label'] == 'Direction']
    assert way['lines'] == ['6 shocks each way']


@pytest.mark.parametrize('each, way', [
    ('each_axis_and_direction', ['6 shocks each way']), ('each_axis', []), ('in_all', None)])
def test_a_number_of_shocks_set_by_itself_is_seeded_and_no_longer_missing(each, way):
    p = state('shock')[0]
    name = p['Record'].steps[-1]['produced'][-1]['name']
    missing = f'No number of shocks is stated for {name}'

    def looked_for():
        return {one.finding for one in open_findings(
            p, p['Record'], p['Life'], p['Life'].event(p['Record'].event), name)}

    assert missing in looked_for()
    run(p, 'project.set_number_of_shocks', specification=name, number_of_shocks=6, each=each,
        derivation='Record')
    assert missing not in looked_for()
    part, sets = filled(p, name, 'srs')
    left = {one['label']: one['lines'] for one in part['not_filled']}
    if way is None:
        assert 'schedule.pulses' not in sets
        assert left['Shocks at full level'] == ['6 in all, over every axis and direction']
    else:
        assert sets['schedule.pulses'][-1] == 6 and left.get('Direction', []) == way


def test_a_number_of_shocks_a_shape_states_is_no_longer_missing():
    p = state('shock')[0]
    name = p['Record'].steps[-1]['produced'][-1]['name']
    p['Record']._steps[-1]['quality'][0]['shocks_to_run'] = {'count': 3, 'directions': 'one'}
    assert not any('number of shocks' in one.finding for one in open_findings(
        p, p['Record'], p['Life'], p['Life'].event(p['Record'].event), name))


@pytest.mark.parametrize('module', MODULES)
def test_what_the_specification_does_not_say_is_named_for_every_module(module):
    p, name = stated(module)
    part, sets = filled(p, name, module)
    assert not set(AT_FULL.values()) & set(sets)
    named = {each['label'] for each in part['not_filled']}
    if module in AT_FULL:
        assert named & {'Time at full level', 'Shocks at full level'}
    for each in part['not_filled']:
        assert set(each) == {'label', 'lines', 'why'} and each['lines'] and each['why']


@pytest.mark.parametrize('module', ['random', 'mimo_random'])
def test_an_object_no_derivation_made_names_itself_and_keeps_the_drafts_schedule(module):
    p, _name = stated(module)
    p.add('Loose', SOURCES[module][1]())
    part, sets = filled(p, 'Loose', module)
    assert not [path for path in sets if path.startswith('schedule')]
    # over what an earlier seed wrote, for a client that applies the answer as it is
    draft = seeds.apply({'title': 'Old, revision A',
                         'specification': {'document': 'Old, revision A', 'clause': ''}}, part['sets'])
    assert draft['title'] == draft['specification']['document'] == 'Loose, not issued'


def test_the_seed_of_a_shaped_shock_has_its_count_grid_and_name():
    p = service()
    limit, _ = made_by(p, 'limit_shocks', **GIVEN, statistic='envelope')
    name, _ = made_by(p, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='1Z+',
                      derivation='Record', shocks=3)
    _part, sets = filled(p, name, 'srs')
    assert sets['schedule.pulses'][-1] == 3 and sets['title'] == f'{name}, not issued'
    # a margin leaves what was stated as it was
    added, _ = made_by(p, 'margin_shock', specification=name, margin_db=3.0, derivation='Record')
    assert filled(p, added, 'srs')[1]['schedule.pulses'][-1] == 3


# ---- the lists -------------------------------------------------------------------------------


def test_only_issued_specifications_are_listed_to_be_issued_to_a_module():
    p, name = issued_from('random')
    p.add('Loose', SOURCES['random'][1]())
    assert 'issued_specification' in projects.verbs_of(p, name)
    assert 'issued_specification' not in projects.verbs_of(p, 'Loose')
    with pytest.raises(ProtocolError, match='not issued'):
        run(p, 'project.issue_to_random', specification='Loose')


def test_a_response_spectrum_is_listed_for_a_pulse_with_why_it_is_none():
    p, name = issued_from('srs')
    for module in ('classical_shock', 'twr'):
        (entry,) = [each for each in seeds.offers(p, module) if each['name'] == name]
        assert 'response spectrum' in entry['refused'] and 'SRS' in entry['refused']
        with pytest.raises(seeds.SeedRefused, match='response spectrum'):
            seeds.seed(p, name, module)


# ---- the rate --------------------------------------------------------------------------------


def test_a_rate_a_recorder_wrote_a_little_off_is_the_rate_it_plainly_has():
    fs = 2047.99999992807
    values = np.zeros((2, 4096))
    values[:, 1000:1200] = np.sin(np.arange(200) * np.pi / 100.0)
    record = TimeHistory(np.arange(4096) / fs, values, response_dof=['1Z+', '2Z+'],
                         ordinate_dim=['acceleration'] * 2, ordinate_unit=['g'] * 2)
    record.source = HARDWARE
    assert sc.twr_reference(record)['fs_hz'] == 2048.0
    made = sc.mimo_twr_reference(record, 'g')
    from hertzforge.io.drive_convert import read_reference
    try:
        assert made['fs_hz'] == 2048.0
        assert read_reference(made['folder']).sidecar['rate_hz'] == 2048.0
    finally:
        seeds.discard({'imports': [{'params': {'path': made['folder']}}]})
    # a rate that is no whole number stays what it is
    record.abscissa = np.arange(4096) / 2048.01
    assert sc.twr_reference(record)['fs_hz'] == pytest.approx(2048.01, rel=1e-9)
