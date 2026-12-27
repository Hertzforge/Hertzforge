"""Tones and replication in the Specify workspace: found, given a class, taken off the floor, laid
back as a mixed specification and raised; and a record conditioned into a replication reference.

Every record is synthetic with its answer known: Gaussian noise of a stated density, sines of
stated amplitude and narrow bands of stated mean square."""

from __future__ import annotations

import copy
import re

import numpy as np
import pytest
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import HARDWARE, SIM, Specification, TimeHistory, TransientSpecification
from hertzforge.core.derivation import replay
from hertzforge.core.environment import content_hash
from hertzforge.core.replication_condition import condition, peak_check
from hertzforge.core.sine import LOG
from hertzforge.core.specify_findings import SpecifyFinding
from hertzforge.core.tones import find_tones, match_tones, tone_floor_specification
from hertzforge.io import seeds
from hertzforge.service import agent_levels, display_units, projects
from hertzforge.service import ops_environment as env
from hertzforge.service import ops_specify_tones as ops
from hertzforge.service.ops_environment import offered_at
from hertzforge.service.protocol import ProtocolError

from .conftest import wire_views
from .test_environment_ops import OPS, request, run, unscreened

FS = 2048.0
N = int(30 * FS)
T = np.arange(N) / FS
FLOOR = 1e-2
CLASSES = '101: sine; 406: narrowband'
BOTH = {'source': 'Run 1', 'more': 'Run 2', 'derivation': 'Record'}


def noise(seed, n=N):
    return np.random.default_rng(seed).standard_normal(n) * np.sqrt(FLOOR * FS / 2)


def band(seed, mean_square=5.0, low=400.0, high=412.0):
    lines = np.fft.rfft(np.random.default_rng(seed).standard_normal(N))
    f = np.fft.rfftfreq(N, 1.0 / FS)
    lines[(f < low) | (f > high)] = 0.0
    y = np.fft.irfft(lines, N)
    return y * np.sqrt(mean_square / np.mean(y ** 2))


def history(x, label=HARDWARE, dofs=None):
    x = np.atleast_2d(x)
    made = TimeHistory(np.arange(x.shape[1]) / FS, x,
                       response_dof=dofs or [f'{k + 1}Z+' for k in range(len(x))],
                       ordinate_dim=['acceleration'] * len(x), ordinate_unit='m/s**2')
    made.source = label
    made.averaging = Averaging(2048, 0.5).filled(x.shape[1], FS)
    return made


def tonal(seed, frequency, amplitude=3.0, label=HARDWARE):
    return history(noise(seed) + band(seed + 50) + amplitude * np.sin(2 * np.pi * frequency * T),
                   label)


def lived(*named, kind='random_and_tones'):
    """A project with these records as the measured sources of one event, a derivation begun."""
    p = Project('Tones')
    run(p, 'project.new_environment', name='Life')
    run(p, 'project.add_environment_event', event='Cruise', kind=kind, duration_s=60.0)
    for name, obj in named:
        p.add(name, obj)
        run(p, 'project.add_environment_source', event='Cruise', source=name,
            source_class='field')
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    for name, _obj in named:
        # taken as it is: that one nobody screened waits is another test's
        run(p, 'project.accept_derivation_finding', derivation='Record', by='A. Person',
            finding=unscreened(name))
    return p


@pytest.fixture(scope='module')
def two_runs():
    return lived(('Run 1', tonal(1, 100.0)), ('Run 2', tonal(2, 102.0)))


@pytest.fixture
def project(two_runs):
    return copy.deepcopy(two_runs)


@pytest.fixture(scope='module')
def lifted_once(two_runs):
    p = copy.deepcopy(two_runs)
    run(p, 'project.lift_tones', classes=CLASSES, **BOTH)
    return p


@pytest.fixture
def lifted(lifted_once):
    return copy.deepcopy(lifted_once)


def mixed(p, margin=None, **given):
    """The floors combined, the tones laid back, a margin put on them; the last floor's name."""
    run(p, 'project.derive_specification', source='Run 1 Floor', more='Run 2 Floor',
        statistic='envelope', max_breakpoints=4, derivation='Record')
    shaped = p['Record'].steps[-1]['produced'][0]['name']
    run(p, 'project.mixed_specification', floor=shaped, tones='Tones of Run 1',
        narrowbands='Narrowbands of Run 1', derivation='Record', **given)
    if margin is not None:
        run(p, 'project.margin_on_tones', floor='Mixed Specification',
            tones='Mixed Specification Sines', margin_db=margin, derivation='Record')
    return p['Record'].steps[-1]['produced'][0]['name']


def table(views, title):
    return next(each for each in views if each['view'] == 'table' and each['title'] == title)


def notes(views):
    return ' '.join(row['value'] for each in views if each.get('title') == 'Notes'
                    for row in each['rows'])


def kinds_of(step):
    """The findings of a step where an issue reads them, `quality[i]['findings']`."""
    return [each['kind'] for entry in step['quality'] for each in entry.get('findings', ())]


# ---- found, and given a class -----------------------------------------------------------------


def test_a_tone_all_tests_agree_on_takes_its_class_as_a_stated_assumption(project, validate):
    views = run(project, 'project.find_tones', **BOTH)
    wire_views(views, validate)
    rows = table(views, 'Candidates')['rows']
    assert [(row[0], row[2], row[3]) for row in rows] == [
        ('A', 'sine', 'sine'), ('B', 'narrowband', 'narrowband')]
    # the line of each at the top says what the tests say, and that nobody chose it
    (first_said,) = [each for each in views if each.get('title') == 'Tones']
    assert [row['label'].partition(', ')[2] for row in first_said['rows']] == [
        'sine, assumed from its tests', 'narrowband, assumed from its tests']
    assert all(word in rows[0][4] for word in ('width', 'kurtosis', 'spread'))
    assert rows[0][8] == '2 of 2', 'one tone, matched over the records'
    # the marks are letters on the plot
    assert [each['label'] for each in views[1]['regions']] == ['A', 'B']
    (step,) = project['Record'].steps
    assert (step['stage'], step['operation']) == ('reduce', 'project.find_tones')
    assert [(each['name'], each['param']) for each in step['reads']] == [
        ('Run 1', 'source'), ('Run 2', 'more')]
    assert step['produced'] == [] and step['chosen']['source'] == {'by': 'default'}, \
        'every source of the event, as the form opens'
    assert step['chosen']['rise_db'] == {'by': 'default'}
    first = step['quality'][0]
    assert first['share_used'] == 1.0 and first['frames'] == project['Run 1'].averaging.frames
    assert [each['suggested'] for each in first['candidates']] == ['sine', 'narrowband']
    assert step['presets'][0]['reference'] == ''
    # nothing is held up, and the record says whose class it is and what it rests on
    (held,) = first['findings']
    found = SpecifyFinding.from_dict(held)
    assert found.kind == 'tones_assumed' and not found.person_only
    assert "the software's suggestion" in found.effect and found.describe() in notes(views)
    assert found.effect.count('width') == found.effect.count('spread') == 2
    assert 'weak' not in found.effect and 'not reliable' not in found.effect
    assert all(each['assumed'] for each in first['candidates'])
    # a person overrules one, and only the other is still assumed
    run(project, 'project.find_tones', classes='406: not a tone', **BOTH)
    (held,) = project['Record'].steps[-1]['quality'][0]['findings']
    assert '101 Hz' in held['effect'] and '406 Hz' not in held['effect']


def test_a_tone_whose_tests_disagree_waits_for_a_person():
    p = moving()          # steady in amplitude, and wider than one line
    given = {'source': 'Run', 'derivation': 'Record'}
    run(p, 'project.find_tones', **given)
    (held,) = p['Record'].steps[-1]['quality'][0]['findings']
    found = SpecifyFinding.from_dict(held)
    assert found.kind == 'tones_undecided' and found.person_only
    assert 'run Find Tones again with a class for each' in found.effect
    with pytest.raises(ProtocolError, match='where its tests disagree: give a class for 153 Hz'):
        run(p, 'project.lift_tones', **given)
    run(p, 'project.lift_tones', classes='153: sine', **given)
    assert 'Tones of Run' in p and 'tones_assumed' not in kinds_of(p['Record'].steps[-1])


@pytest.mark.parametrize(('seconds', 'amplitude', 'weak', 'unreliable'), [
    # looks at a band of random 0.1 Hz wide: 0.8 in 8 s, 1.2 in 12 s
    (8, 3.0, True, False), (12, 3.0, False, False),
    # by hand, in 4 Hz of a floor of 0.01: rms 0.2, and a sine's is its amplitude over root two,
    # so 0.5 is 1.77 times it and 1.0 is 3.54 times
    (30, 0.5, False, True), (30, 1.0, False, False)])
def test_a_class_on_weak_evidence_says_so(seconds, amplitude, weak, unreliable):
    x = (noise(4) + amplitude * np.sin(2 * np.pi * 100.0 * T))[..., :int(seconds * FS)]
    p = lived(('Run', history(x)))
    run(p, 'project.find_tones', source='Run', derivation='Record')
    (held,) = p['Record'].steps[-1]['quality'][0]['findings']
    assert held['kind'] == 'tones_assumed'
    assert ('weak evidence of a sine' in held['effect']) == weak
    assert ('not reliable' in held['effect']) == unreliable


def test_a_level_the_spectrum_does_not_give_is_not_cautioned_about():
    quiet = noise(4) + 0.5 * np.sin(2 * np.pi * 100.0 * T)
    for x, resolution in ((quiet, 2.0),                 # lines too coarse
                          (quiet + 0.5 * np.sin(2 * np.pi * 105.0 * T), 0.5)):
        p = lived(('Run', history(x)))
        run(p, 'project.find_tones', source='Run', derivation='Record', resolution=resolution)
        said = [each['effect'] for each in p['Record'].steps[-1]['quality'][0]['findings']
                if each['kind'] == 'tones_assumed']
        assert said and ('not reliable' in said[0]) == (resolution == 0.5)
    # one 2 Hz away reaches into the band, 2 Hz to each side, and one 5 Hz away does not
    p = lived(('Run', history(quiet + 0.5 * np.sin(2 * np.pi * 102.0 * T))))
    views = run(p, 'project.find_tones', source='Run', derivation='Record', resolution=0.5)
    assert len(table(views, 'Candidates')['rows']) == 2 and 'not reliable' not in notes(views)


def test_a_step_recorded_before_a_class_was_assumed_is_done_again_as_it_was(project, monkeypatch):
    run(project, 'project.find_tones', **BOTH)
    read, work = [], ops._work
    monkeypatch.setattr(ops, '_work', lambda *a: read.append(work(*a)) or read[-1])
    assert replay(project, project['Record'])['matches']
    assert read[-1].classes == ['sine', 'narrowband']
    del project['Record']._steps[-1]['quality'][0][ops.AGREED]
    replay(project, project['Record'])
    assert read[-1].classes == ['undecided', 'undecided']


def test_the_numbers_are_the_mathematics_own(project):
    views = run(project, 'project.find_tones', classes=CLASSES, **BOTH)
    found = []
    for name in ('Run 1', 'Run 2'):
        data = project[name]
        found.append(find_tones(data, averaging=data.averaging).confirmed(['sine', 'narrowband']))
    expected = match_tones(found)
    rows = table(views, 'Tones over the records')['rows']
    assert [row[0] for row in rows] == [f'{t.frequency:.6g}' for t in expected]
    # rounded once, when they are put in the units shown, and so as the marks have them
    assert rows[0][4] == f'{expected[0].amplitude:.8g}'
    assert rows[1][5] == f'{expected[1].level:.8g}'
    assert expected[0].amplitude == pytest.approx(3.0, rel=0.03)
    assert kinds_of(project['Record'].steps[-1]) == [], 'every one has a class, so nothing waits'


def test_a_class_is_read_by_frequency_and_refused_where_it_fits_none(project):
    for text, said in (('250: sine', 'no candidate is there'),
                       ('101: sine; 101.2: narrowband', 'two classes'),
                       ('101: loud', 'does not give a tone its class'),
                       ('sine', 'does not give a tone its class')):
        with pytest.raises(ProtocolError, match=said):
            run(project, 'project.find_tones', classes=text, **BOTH)
    assert project['Record'].steps == []


def test_a_tone_past_a_roll_off_is_said_and_not_judged_unless_the_band_is_stated():
    from scipy import signal
    sos = signal.butter(8, 400.0, fs=FS, output='sos')
    x = signal.sosfilt(sos, noise(3)) + 0.02 * np.sin(2 * np.pi * 800.0 * T)
    p = lived(('Run', history(x)))
    given = {'source': 'Run', 'derivation': 'Record'}
    views = run(p, 'project.find_tones', **given)
    assert table(views, 'Candidates')['rows'] == []
    assert 'not judged' in notes(views)
    assert 'not judged' in ' '.join(p['Record'].steps[0]['quality'][0]['notes'])
    asked = ops.suggest_band(p, given)
    low, high = (float(each) for each in asked['value'].split('-'))
    assert low < 10.0 and 350.0 < high < 500.0 and 'rolls off' in asked['reason']
    views = run(p, 'project.find_tones', band='700-900', **given)
    assert any(abs(float(row[1]) - 800.0) < 1.0 for row in table(views, 'Candidates')['rows'])


def test_a_gap_is_never_bridged_and_the_run_read_is_said():
    x = tonal(4, 100.0)
    x.ordinate[0, 5000] = np.nan
    p = lived(('Run', x))
    views = run(p, 'project.find_tones', source='Run', leave_out='20-20.5', derivation='Record')
    entry = p['Record'].steps[0]['quality'][0]
    assert entry['share_used'] == pytest.approx((20.0 - 5001 / FS) / 30.0, abs=1e-3)
    assert 'the longest of 3 unbroken runs' in notes(views)


def test_a_record_without_an_averaging_is_read_at_a_spacing_its_length_allows():
    x = tonal(4, 100.0)
    x.averaging = None
    p = lived(('Run', x))
    views = run(p, 'project.find_tones', source='Run')
    said = re.search(r'at a line spacing of (\S+) Hz', notes(views))
    # the spacing it names is the one it read with
    typed = run(p, 'project.find_tones', source='Run', resolution=float(said[1]))
    assert table(typed, 'Candidates')['rows'] == table(views, 'Candidates')['rows']


def test_a_moving_tone_is_followed_over_its_range():
    phase = 2 * np.pi * np.cumsum(np.linspace(150.0, 156.0, N)) / FS
    p = lived(('Run', history(noise(5) + 20.0 * np.sin(phase))))
    given = {'source': 'Run', 'classes': '153: sine', 'match_percent': 5.0, 'resolution': 4.0}
    still = table(run(p, 'project.find_tones', **given), 'Tones over the records')['rows'][0]
    assert still[1] == still[2]
    row = table(run(p, 'project.find_tones', follow=True, **given),
                'Tones over the records')['rows'][0]
    assert float(row[1]) == pytest.approx(150.0, abs=1.0)
    assert float(row[2]) == pytest.approx(156.0, abs=1.0)
    assert float(row[4]) == pytest.approx(20.0, rel=0.1)
    assert 'the highest each track reached' in row[9]


# ---- off the floor ----------------------------------------------------------------------------


def test_an_undecided_tone_is_not_taken_off(project):
    before = list(project)
    with pytest.raises(ProtocolError, match='a person says what a tone is.*40[56]'):
        run(project, 'project.lift_tones', classes='101: sine; 406: undecided', **BOTH)
    assert list(project) == before and project['Record'].steps == []


def test_the_floor_left_goes_on_and_the_tones_are_held(project, validate):
    views = run(project, 'project.lift_tones', classes=CLASSES, **BOTH)
    wire_views(views, validate)
    (step,) = project['Record'].steps
    assert step['stage'] == 'combine'
    assert [each['name'] for each in step['produced']] == [
        'Run 1 Floor', 'Run 2 Floor', 'Tones of Run 1', 'Narrowbands of Run 1']
    data = project['Run 1']
    direct = find_tones(data, averaging=data.averaging).confirmed(['sine', 'narrowband']).lift()
    np.testing.assert_array_equal(project['Run 1 Floor'].ordinate, direct.floor.ordinate)
    f = project['Run 1 Floor'].abscissa
    under = (f > 95) & (f < 108) | (f > 395) & (f < 417)
    level = 10 * np.log10(np.mean(project['Run 1 Floor'].ordinate[0, under]) / FLOOR)
    assert abs(level) < 1.0, 'the accuracy stated'
    assert project['Run 1 Floor'].source == HARDWARE
    assert project['Tones of Run 1'].comment == ops.MEASURED
    # the accuracy is with the step, in what is said and in the help
    assert ops.ACCURACY in step['quality'][0]['notes'] and ops.ACCURACY in notes(views)
    assert ops.ACCURACY in OPS['project.lift_tones'].summary
    assert kinds_of(step) == []


def test_what_is_no_tone_stays_in_the_floor(project):
    run(project, 'project.lift_tones', classes='101: sine; 406: not a tone', **BOTH)
    assert 'Narrowbands of Run 1' not in project
    f = project['Run 1 Floor'].abscissa
    held = project['Run 1 Floor'].ordinate[0, (f > 401) & (f < 411)]
    assert held.mean() > 20 * FLOOR


def test_several_sines_read_as_one_are_taken_apart():
    x = noise(6) + 3.0 * np.sin(2 * np.pi * 200.0 * T) + 2.0 * np.sin(2 * np.pi * 200.6 * T)
    p = lived(('Run', history(x)))
    given = {'source': 'Run', 'resolution': 2.0}
    row = table(run(p, 'project.find_tones', **given), 'Candidates')['rows'][0]
    assert row[2] == 'separate sines'
    run(p, 'project.lift_tones', classes='200: separate sines', **given)
    tones = p['Tones of Run'].tones
    assert [t.frequency[0] for t in tones] == pytest.approx([200.0, 200.6], abs=0.05)
    assert [t.amplitude.max() for t in tones] == pytest.approx([3.0, 2.0], rel=0.05)


def test_a_floor_that_does_not_add_up_is_a_finding(project, monkeypatch):
    from hertzforge.core.tones import LiftedFloor
    monkeypatch.setattr(LiftedFloor, 'error', property(lambda _self: 0.2))
    views = run(project, 'project.lift_tones', classes=CLASSES, **BOTH)
    step = project['Record'].steps[0]
    assert set(kinds_of(step)) == {'floor_unbalanced'}
    assert 'Floor and tones do not add up (Run 1' in notes(views)


def test_records_at_several_places_need_the_dof_written_at():
    x = np.vstack([noise(7), noise(8)]) + 3.0 * np.sin(2 * np.pi * 100.0 * T)
    p = lived(('Run', history(x)))
    with pytest.raises(ProtocolError, match='say the DOF'):
        run(p, 'project.lift_tones', source='Run', classes='100: sine')
    run(p, 'project.lift_tones', source='Run', classes='100: sine', dof='7Z+')
    assert p['Tones of Run'].response_dof == ['7Z+']
    assert p['Run Floor'].response_dof == ['1Z+', '2Z+']


def test_only_an_acceleration_record_is_lifted():
    x = tonal(9, 100.0)
    x.ordinate_dim = ['velocity']
    p = lived(('Run', x))
    with pytest.raises(ProtocolError, match='takes accelerations'):
        run(p, 'project.lift_tones', source='Run', classes='100: sine; 406: narrowband')


def test_shaping_a_floor_as_lifted_says_it_is_no_limit(project):
    run(project, 'project.lift_tones', **BOTH, classes=CLASSES)
    views = run(project, 'project.shape_profile', limit='Run 1 Floor', max_breakpoints=20,
                derivation='Record', keep=True)
    assert 'Run 1 Floor is a record as measured, with no statistic' in str(views)
    assert 'no statistic over records in it' in project['Record'].steps[-1]['note']


# ---- the mixed specification ------------------------------------------------------------------


def test_a_tone_for_several_channels_says_what_it_does_not_carry():
    from hertzforge.core.tones import tone_specification

    for op in ('project.lift_tones', 'project.mixed_specification'):
        for words in ('its own level at each', 'axis directions chosen',
                      'a finding says that this was assumed'):
            assert words in OPS[op].summary, words
    said = ' '.join(tone_specification.__doc__.split())
    for words in ('move together, in phase', 'axis directions chosen',
                  'the relation between channels is not derived from them'):
        assert words in said, words


def test_the_mixed_specification_seeds_the_mixed_mode_test(lifted, validate):
    name = mixed(lifted)
    assert name == 'Mixed Specification' and isinstance(lifted[name], Specification)
    step = lifted['Record'].steps[-1]
    assert step['stage'] == 'shape'
    assert [each['param'] for each in step['reads']] == ['floor', 'tones', 'narrowbands']
    # the seed finds the sines beside the floor and reads both
    offer = next(each for each in seeds.offers(lifted, 'mixed') if each['name'] == name)
    assert offer['tones'] == 'Mixed Specification Sines'
    seeded = seeds.seed(lifted, name, 'mixed', tones=offer['tones'])
    parts = next(each['value'] for each in seeded['sets'] if each['path'] == 'parts')
    assert [each['kind'] for each in parts] == ['floor', 'tone', 'narrowband']
    # no step stated a tolerance on the tone, so the bands the test runs it to are the draft's
    (open_,) = [each for each in seeded['not_filled'] if each['label'] == 'Tolerance on Tone 1']
    assert open_['why'] == ('The draft keeps its own, 1.5 dB alarm each way and 3 dB abort each way '
                            'in a new one; set it under Tones & Bands')
    assert parts[1]['schedule']['band_hz'] == pytest.approx([100.0, 102.0], abs=0.05), \
        'the tone sweeps the range it moved over between the records'
    assert parts[1]['amplitude_g'] == pytest.approx(3.0 / 9.80665, rel=0.03)
    assert parts[2]['width_hz'] == pytest.approx(12.0, abs=1.0)
    # and it is what the mathematics writes from the same tones
    found = [find_tones(lifted[each], averaging=lifted[each].averaging).confirmed(
        ['sine', 'narrowband']) for each in ('Run 1', 'Run 2')]
    shaped = lifted['Record'].steps[-1]['reads'][0]['name']
    direct = tone_floor_specification(lifted[shaped], match_tones(found), 60.0, fixed_hz=1.0)
    np.testing.assert_array_equal(lifted[name].ordinate, direct.floor.ordinate)
    assert lifted[name].narrowbands[0].level == pytest.approx(direct.narrowbands[0].level)
    assert lifted['Mixed Specification Sines'].tones[0].segment_rate == pytest.approx(
        direct.tones.tones[0].segment_rate)
    assert lifted[name].source == HARDWARE


def test_what_is_mixed_is_not_recomputed_and_its_tones_do_not_change_once_issued(lifted):
    name = mixed(lifted)
    sines = f'{name} Sines'
    for each in (name, sines):
        with pytest.raises(ValueError, match="of 'Record' made; do that step again"):
            lifted.refresh(each)
    accept_no_check(lifted)
    run(lifted, 'project.issue_derivation', with_open=True, derivation='Record', specification=name,
        by='A. Person')
    for each in (name, sines):
        with pytest.raises(ValueError, match='does not change'):
            lifted.refresh(each)


def test_a_small_range_is_a_fixed_tone_and_a_sweep_can_be_logarithmic(lifted):
    mixed(lifted, fixed_hz=5.0)
    (tone,) = lifted['Mixed Specification Sines'].tones
    assert tone.frequency == pytest.approx([101.0, 101.0], abs=0.05)
    run(lifted, 'project.mixed_specification', floor='Run 1 Floor Derived Specification',
        tones='Tones of Run 1', sweep='log', sweep_seconds=30.0)
    (tone,) = lifted[list(lifted)[-1]].tones
    assert tone.segment_type[0] == LOG
    assert tone.segment_rate[0] == pytest.approx(np.log2(102.0 / 100.0) / 0.5, rel=0.03)


def test_what_cannot_be_mixed_is_refused(lifted):
    name = mixed(lifted)
    for given, said in (({'floor': 'Run 1 Floor Derived Specification'}, 'name the tones'),
                        ({'floor': name, 'tones': 'Tones of Run 1'}, 'narrow bands of its own'),
                        ({'floor': 'Run 1 Floor Derived Specification',
                          'narrowbands': 'Run 1 Floor Derived Specification'}, 'no narrow band')):
        with pytest.raises(ProtocolError, match=said):
            run(lifted, 'project.mixed_specification', **given)


def test_a_margin_on_tones_is_its_own_step_and_leaves_the_floor(lifted, validate):
    name = mixed(lifted, margin=6.0)
    step = lifted['Record'].steps[-1]
    assert (step['stage'], step['params']['margin_db']) == ('margin_duration', 6.0)
    base, raised = lifted['Mixed Specification'], lifted[name]
    np.testing.assert_array_equal(base.ordinate, raised.ordinate)
    assert raised.narrowbands[0].level == pytest.approx(
        base.narrowbands[0].level * 10 ** 0.6)
    was, now = (lifted[each].tones[0] for each in ('Mixed Specification Sines', f'{name} Sines'))
    assert now.amplitude == pytest.approx(was.amplitude * 10 ** 0.3)
    assert now.frequency == pytest.approx(was.frequency)
    assert seeds.seed(lifted, name, 'mixed', tones=f'{name} Sines')
    for given, said in (({'floor': 'Run 1 Floor Derived Specification'}, 'nothing to raise'),
                        ({'floor': name, 'margin_db': 0.0}, 'changes nothing')):
        with pytest.raises(ProtocolError, match=said):
            run(lifted, 'project.margin_on_tones', **given)


def test_more_tones_than_a_test_plays_is_said(lifted):
    from hertzforge.core.mixed_mode import Tone
    from hertzforge.core.sine import SineSweepSpecification
    lifted.add('Many', SineSweepSpecification(
        [Tone(100.0 + 10 * k, 1.0, name=f'T{k}').sine_tone(10.0) for k in range(13)], ['1Z+'],
        ordinate_unit='m/s**2'))
    mixed(lifted)
    views = run(lifted, 'project.mixed_specification', tones='Many',
                floor='Run 1 Floor Derived Specification')
    assert 'It has 13 sines, and a Mixed Mode test plays at most 12' in notes(views)


# ---- the record: replay, agents, issue --------------------------------------------------------


def test_the_whole_route_replays_and_does_not_when_a_source_changed(lifted):
    run(lifted, 'project.find_tones', classes=CLASSES, **BOTH)
    mixed(lifted, margin=3.0)
    run(lifted, 'project.replication_reference', source='Run 1', trim='1-9', taper_s=0.5,
        derivation='Record')
    said = replay(lifted, lifted['Record'])
    assert said['matches'] and said['identical']
    lifted['Run 2'].ordinate[0, 100] += 50.0
    assert not replay(lifted, lifted['Record'])['matches']


def test_the_session_is_a_script_that_makes_the_same(lifted):
    lines = [line for line in lifted.journal if 'run_operation' in line]
    assert len(lines) == 1
    again = Project()
    for name in ('Run 1', 'Run 2'):
        again.add(name, copy.deepcopy(lifted[name]))
    assert 'import hertzforge.service.ops_environment' in lifted.session_script()
    import hertzforge.service.ops_environment
    exec(lines[0], {'project': again, 'hertzforge': hertzforge})      # noqa: S102
    np.testing.assert_array_equal(again['Run 2 Floor'].ordinate, lifted['Run 2 Floor'].ordinate)


def test_an_agents_classes_wait_for_a_person(project):
    run(project, 'project.lift_tones', 'helper', classes=CLASSES, **BOTH)
    assert project['Record'].steps[0]['chosen']['classes'] == {'by': 'agent', 'name': 'helper'}
    name = mixed(project)
    issue = {'derivation': 'Record', 'specification': name, 'by': 'A. Person'}
    with pytest.raises(ProtocolError, match='an agent chose .*Classes .* in step 1'):
        run(project, 'project.issue_derivation', **issue)
    accept_no_check(project)
    run(project, 'project.issue_derivation', with_open=True, approve_agent=True, **issue)
    record = project['Record']
    assert record.frozen
    # the sines are made by the step that made the floor, so the sealed record holds their hash
    made = {each['name']: each['sha256'] for each in record.steps[-1]['produced']}
    assert made[f'{name} Sines'] == content_hash(project[f'{name} Sines'])
    # the sines are found by name once the floor has gone to its environment's group
    assert seeds.seed(project, name, 'mixed', tones=f'{name} Sines')
    with pytest.raises(ProtocolError, match='takes no more steps'):
        run(project, 'project.find_tones', **BOTH)


def test_the_levels_of_the_operations_and_suggestions():
    for op in ops.OPERATIONS:
        assert agent_levels.OPERATIONS[op.id] == agent_levels.PLAN
        stage = [s for s, offered in env.STAGE_OPERATIONS.items() if op.id in [o.op for o in offered]]
        assert len(stage) == 1
    assert {agent_levels.METHODS[each] for each in ops.SUGGESTIONS} == {agent_levels.OBSERVE}
    assert agent_levels.OPERATIONS['project.accept_derivation_finding'] \
        == agent_levels.PERSON_ONLY
    assert 'project.find_tones' in env.offered_at('reduce', 'random')
    assert 'project.mixed_specification' not in env.offered_at('shape', 'random')
    assert 'project.replication_reference' in env.offered_at('check_issue', 'replication')


def test_simulated_stays_marked_to_the_end(two_runs):
    p = lived(('Run 1', tonal(1, 100.0)), ('Run 2', tonal(2, 102.0, label=SIM)))
    run(p, 'project.lift_tones', classes=CLASSES, **BOTH)
    assert (p['Run 1 Floor'].source, p['Run 2 Floor'].source) == (HARDWARE, SIM)
    assert 'simulated data' in p['Tones of Run 1'].comment
    # a measured floor under tones some of which are simulated
    run(p, 'project.derive_specification', source='Run 1 Floor', statistic='envelope')
    floor = list(p)[-1]
    assert p[floor].source == HARDWARE
    run(p, 'project.mixed_specification', floor=floor, tones='Tones of Run 1')
    assert p['Mixed Specification'].source == SIM
    run(p, 'project.margin_on_tones', floor='Mixed Specification',
        tones='Mixed Specification Sines')
    assert p[list(p)[-2]].source == SIM and 'simulated' in p[list(p)[-1]].comment
    p.add('Sim', tonal(3, 100.0, label=SIM))
    run(p, 'project.replication_reference', source='Sim')
    assert p['Sim Reference'].source == SIM


def test_a_part_of_unknown_origin_leaves_no_label(lifted):
    lifted['Tones of Run 1'].comment = ''
    assert lifted[mixed(lifted)].source is None


def test_a_preview_reads_every_source_and_leaves_nothing(project, monkeypatch, validate):
    before, steps = list(project), len(project['Record'].steps)
    out = request(project, monkeypatch)({
        'op': 'project.lift_tones', 'preview': True, 'params': {**BOTH, 'classes': CLASSES}})
    wire_views(out['views'], validate)
    assert [row['label'] for row in out['views'][2]['rows']] == ['Would add'] * 4
    assert list(project) == before and len(project['Record'].steps) == steps


# ---- replication ------------------------------------------------------------------------------


def bursts():
    """A record that is not Gaussian: noise in bursts."""
    x = noise(11) * (1.0 + 4.0 * (np.sin(2 * np.pi * 0.5 * T) > 0.9))
    return x


@pytest.fixture
def flown():
    return lived(('Run', history(np.vstack([bursts(), noise(12)]))), kind='replication')


def test_the_reference_is_the_conditioned_record_and_seeds_replication(flown, validate):
    views = run(flown, 'project.replication_reference', source='Run', records='1', trim='2-12',
                taper_s=1.0, high_pass=10.0, sample_rate=4096.0, at_rest=True,
                derivation='Record')
    wire_views(views, validate)
    made = flown['Run Reference']
    assert isinstance(made, TransientSpecification) and made.sample_rate == pytest.approx(4096.0)
    data = flown['Run']
    one = TimeHistory(data.abscissa, data.ordinate[:1], response_dof=['1Z+'],
                      ordinate_dim=['acceleration'], ordinate_unit='m/s**2')
    direct = condition(one, trim=(2.0, 12.0), taper_s=1.0, high_pass=10.0, resample_to=4096.0,
                       at_rest=True)
    np.testing.assert_array_equal(made.ordinate, direct.history.ordinate)
    (step,) = flown['Record'].steps
    # half the sample rate takes the upper half of the noise, and the level with it
    assert step['stage'] == 'check_issue' and kinds_of(step) == ['level_conditioned']
    entry = step['quality'][0]
    assert entry['share_used'] == pytest.approx(1 / 3, abs=1e-3)
    assert [each['step'] for each in entry['conditioning']] == [
        'trim', 'taper', 'filter', 'resample', 'at_rest']
    assert 'polyphase' in notes(views), 'how it was resampled'
    # a non-Gaussian record stays one
    assert entry['kurtosis']['measured'][0] > 5.0 and entry['kurtosis']['reference'][0] > 5.0
    # the motion a table has to make, for the person to see
    shown = {row['label']: row['value'] for row in views[1]['rows']}
    for each in peak_check(direct.history).peaks:
        assert shown[f'Peak {each["quantity"]}, 1Z+'] == pytest.approx(each['value'])
    seeded = seeds.seed(flown, 'Run Reference', 'twr')
    text = seeded['imports'][0]['params']['text']
    played = np.array([float(line) for line in text.split()])
    assert played[:1000] == pytest.approx(made.ordinate[0, :1000] / 9.80665, abs=1e-9)
    accept_no_check(flown)
    run(flown, 'project.issue_derivation', with_open=True, by='A. Person')
    assert flown['Record'].frozen


def test_nothing_is_done_that_was_not_asked(flown):
    views = run(flown, 'project.replication_reference', source='Run', sample_rate=FS,
                at_rest=False)
    np.testing.assert_array_equal(flown['Run Reference'].ordinate, flown['Run'].ordinate)
    assert 'was not resampled' in notes(views) and 'as measured' in notes(views)
    assert 'not put at rest' in notes(views)


def test_a_scale_needs_its_reason_and_is_a_finding(flown):
    given = {'source': 'Run', 'scale': 0.5, 'derivation': 'Record', 'at_rest': False}
    with pytest.raises(ProtocolError, match='say why it is scaled by 0.5'):
        run(flown, 'project.replication_reference', **given)
    assert flown['Record'].steps == []
    views = run(flown, 'project.replication_reference', scale_reason='The station is small',
                **given)
    step = flown['Record'].steps[0]
    assert kinds_of(step) == ['reference_scaled', 'ends_not_at_rest']
    held = step['quality'][0]['findings'][0]
    assert held['person_only'] and 'The station is small' in held['effect']
    assert '-6.02 dB' in notes(views)
    np.testing.assert_allclose(flown['Run Reference'].ordinate, 0.5 * flown['Run'].ordinate)


def test_there_is_no_time_compression_to_ask_for():
    assert not [p.name for p in OPS['project.replication_reference'].params
                if 'compress' in p.name or 'speed' in p.name]


def test_a_gap_is_refused_and_the_longest_run_named(flown):
    for given in ({'leave_out': '5-5.1'}, {'leave_out': '5-5.1', 'trim': '4-9'}):
        with pytest.raises(ProtocolError, match=r'never bridged.*longest unbroken run is 5\.1'):
            run(flown, 'project.replication_reference', source='Run', **given)
    with pytest.raises(ProtocolError, match='never closed up'):
        run(flown, 'project.replication_reference', source='Run', trim='1-4; 6-9')
    run(flown, 'project.replication_reference', source='Run', leave_out='5-5.1', trim='6-20')
    assert flown['Run Reference'].abscissa[0] == pytest.approx(6.0)


def test_a_peak_past_the_station_is_a_finding(flown):
    views = run(flown, 'project.replication_reference', source='Run', records='2', high_pass=10.0,
                taper_s=1.0, at_rest=True, derivation='Record', most_acceleration=1.0,
                most_velocity=1e-4, most_displacement=1e-7)
    assert kinds_of(flown['Record'].steps[0]) == [
        'peak_acceleration', 'peak_velocity', 'peak_displacement']
    assert [row['status'] for row in views[1]['rows'] if row['label'].startswith('Peak')
            and 'about the mean' not in row['label']] == ['fail'] * 3


# ---- suggestions ------------------------------------------------------------------------------


def test_each_suggestion_comes_with_its_reason(project, flown):
    # as the workspace asks: the sources are ticked apart from the form
    asked = ops.suggest_classes(project, {'derivation': 'Record'})
    assert ops.class_entries(asked['value'])[0][1] == 'sine'
    assert ops.class_entries(asked['value'])[1][1] == 'narrowband'
    assert asked['reason'].startswith('The rules give every tone a class. ')
    assert 'kurtosis' in asked['reason']
    run(project, 'project.find_tones', classes='101: narrowband; 406: narrowband', **BOTH)
    again = ops.suggest_classes(project, {'derivation': 'Record'})
    assert again['value'] == '101: narrowband; 406: narrowband', 'what was decided, not the tests'
    assert ops.suggest_band(project, dict(BOTH))['value'] == ''
    form = {'derivation': 'Record'}
    assert ops.suggest_taper(flown, form)['value'] == pytest.approx(1.5, rel=1e-3)
    ten = ops.suggest_taper(flown, {**form, 'high_pass': 5.0})
    assert ten['value'] == 2.0 and '10 periods of the 5 Hz' in ten['reason']
    held = ops.suggest_taper(flown, {**form, 'high_pass': 5.0, 'trim': '1-5'})
    assert held['value'] == pytest.approx(1.0, rel=1e-3) and 'may not bring' in held['reason']
    flown['Run'].ordinate[:, [0, -1]] = 0.0
    assert ops.suggest_taper(flown, form)['value'] == 0.0
    assert set(ops.SUGGESTIONS) == {p.suggest for op in ops.OPERATIONS for p in op.params
                                    if p.suggest}


def test_a_suggestion_is_answered_by_the_service(project):
    state = projects.OpenProject(project)
    said = ops.suggestion(state, 'project.suggest_tone_classes', {'source': 'Run 1'})
    assert set(said) == {'value', 'reason'}
    with pytest.raises(ProtocolError, match='open project'):
        ops.suggestion(None, 'project.suggest_taper', {})


def test_a_table_goes_out_in_the_display_units(project):
    views = run(project, 'project.find_tones', classes=CLASSES, **BOTH)
    si = float(table(views, 'Tones over the records')['rows'][0][4])
    display_units.convert(views, 'in-slinch-lbf-s')
    held = table(views, 'Tones over the records')
    assert held['columns'][4] != 'Amplitude [m/s²]'
    assert float(held['rows'][0][4]) != pytest.approx(si)


def test_a_sine_alone_in_its_record_is_found_and_lifted():
    p = lived(('Run 1', history(3.0 * np.sin(2.0 * np.pi * 100.0 * np.arange(N) / FS))))
    rows = table(run(p, 'project.find_tones', source='Run 1', derivation='Record'),
                 'Candidates')['rows']
    assert [row[2] for row in rows] == ['sine'] and '100' in str(rows[0])
    run(p, 'project.lift_tones', source='Run 1', derivation='Record', classes='100: sine')
    (tone,) = p['Tones of Run 1'].tones
    assert tone.frequency == pytest.approx(100.0, abs=0.01)
    assert np.max(tone.amplitude) == pytest.approx(3.0, rel=1e-3)


# ---- what a form offers, and what its picture shows --------------------------------------------


def moving(seed=5):
    phase = 2 * np.pi * np.cumsum(np.linspace(150.0, 156.0, N)) / FS
    return lived(('Run', history(noise(seed) + 20.0 * np.sin(phase))))


def plots(views):
    return [each for each in views if each['view'] == 'spectrum']


def test_a_tone_that_moves_is_worth_following(project):
    form = {'source': 'Run', 'match_percent': 5.0}
    p = moving()
    said = ops.suggest_follow(p, form)
    assert said['value'] is True
    assert said['reason'].startswith('153') and 'a sine whose frequency moves' in said['reason']
    assert ops.suggest_follow(project, {'source': 'Run 1'}) == {
        'value': False, 'reason': 'No tone in these records moves in frequency.'}


def test_a_followed_tone_is_drawn_against_time():
    p = moving()
    given = {'source': 'Run', 'classes': '153: sine', 'match_percent': 5.0, 'resolution': 4.0}
    assert not [each for each in plots(run(p, 'project.find_tones', **given))
                if each['title'] == 'Frequency of the tones followed']
    (drawn,) = [each for each in plots(run(p, 'project.find_tones', follow=True, **given))
                if each['title'] == 'Frequency of the tones followed']
    (line,) = drawn['curves'] if 'curves' in drawn else drawn['series']
    assert min(line['y']) == pytest.approx(150.0, abs=1.0)
    assert max(line['y']) == pytest.approx(156.0, abs=1.0)


def test_the_suggestion_names_the_tones_whose_tests_disagree(project):
    form = {'source': 'Run 1', 'classes': ''}
    assert 'disagree' not in ops.suggest_classes(project, form)['reason']
    p = moving()
    said = ops.suggest_classes(p, {'source': 'Run', 'match_percent': 5.0})
    assert 'The tests disagree on 153' in said['reason']
    assert 'look at it before confirming' in said['reason']


def test_the_mixed_specification_opens_on_what_was_lifted_last(lifted):
    run(lifted, 'project.derive_specification', source='Run 1 Floor', more='Run 2 Floor',
        statistic='envelope', max_breakpoints=4, derivation='Record')
    shaped = lifted['Record'].steps[-1]['produced'][0]['name']
    views = run(lifted, 'project.mixed_specification', floor=shaped, derivation='Record')
    step = lifted['Record'].steps[-1]
    read = {each['name'] for each in step['reads']}
    assert {'Tones of Run 1', 'Narrowbands of Run 1'} <= read
    assert step['params']['tones'] == 'Tones of Run 1'
    assert 'Taken as Lift Tones left them' in notes(views)
    assert 'Nobody stated the test time' in notes(views)
    marks = [each for plot in plots(views) for each in plot.get('regions', ())]
    assert len(marks) == 2 and any('peak' in each['label'] for each in marks)


@pytest.mark.parametrize('picked', ['', ' Sines'])
@pytest.mark.parametrize('margin', [None, 3.0])
def test_a_mixed_specification_has_one_time_whichever_of_its_objects_is_picked(
        lifted, picked, margin):
    """The floor is what the form opens on, and its tones run as long as it does."""
    p = lifted
    floor = mixed(p, margin)
    sines = seeds.sines_of(p, floor)
    before = p[sines].tones[0]
    views = run(p, 'project.set_test_duration', specification=floor + picked, test_duration=120.0,
                derivation='Record')
    assert seeds.sines_of(p, floor) == sines, 'the tones are still the floor\'s own'
    after = p[sines].tones[0]
    assert before.duration() == pytest.approx(60.0) and after.duration() == pytest.approx(120.0)
    assert np.array_equal(after.amplitude, before.amplitude)
    assert [seeds._time_on_test(p['Record'], each) for each in (floor, sines)] == [120.0, 120.0]
    assert sines in str(views)
    assert replay(p, p['Record'])['identical']
    assert not any('Nobody stated the test time' in step['note'] for step in p['Record'].steps)
    count = len(p['Record'].steps)
    run(p, 'project.set_test_duration', specification=floor + picked, test_duration=240.0,
        derivation='Record')
    assert len(p['Record'].steps) == count, 'a time set again replaces the one before'
    assert p[seeds.sines_of(p, floor)].tones[0].duration() == pytest.approx(240.0)
    assert replay(p, p['Record'])['identical']
    run(p, 'project.undo_last_step', derivation='Record', by='A. Person')
    assert p[sines].tones[0].duration() == pytest.approx(120.0)
    run(p, 'project.undo_last_step', derivation='Record', by='A. Person')
    assert p[sines].tones[0].duration() == pytest.approx(60.0)


def test_a_floor_without_the_lifted_tones_is_made_where_a_person_clears_them(lifted):
    run(lifted, 'project.derive_specification', source='Run 1 Floor', more='Run 2 Floor',
        statistic='envelope', max_breakpoints=4, derivation='Record')
    shaped = lifted['Record'].steps[-1]['produced'][0]['name']
    with pytest.raises(ProtocolError):
        run(lifted, 'project.mixed_specification', floor=shaped, tones='', narrowbands='',
            derivation='Record')


# ---- who chose the tolerance ------------------------------------------------------------------


def stated(p):
    views = run(p, 'project.derivation_stages', derivation='Record')
    rows = table(views, 'Tolerance of what would be issued')['rows']
    asked = {row[0]: row[2] for row in table(views, 'What issuing asks')['rows']}
    return rows, asked['specification']


def test_a_tolerance_nobody_chose_is_said_before_the_issue_and_can_be_set_there(lifted):
    name = mixed(lifted, margin=3.0)
    rows, said = stated(lifted)
    assert rows == [[name, 'Alarm', '±3 dB', 'Default'], [name, 'Abort', '±6 dB', 'Default']]
    assert said == ("Nobody chose its tolerance: alarm ±3 dB, abort ±6 dB are the project's own "
                    'default. Set Tolerance changes them')
    assert 'project.set_tolerance' in offered_at('check_issue', 'random_and_tones')
    run(lifted, 'project.set_tolerance', specification=name, alarm_db=3.0, abort_db=4.0,
        derivation='Record')
    rows, said = stated(lifted)
    # a value a person stated is theirs, also where it is what the default was
    assert rows == [[name, 'Alarm', '±3 dB', 'Person'], [name, 'Abort', '±4 dB', 'Person']]
    assert said == ''
    # what the edit is of keeps its narrow bands
    assert len(lifted[name].narrowbands) == 1
