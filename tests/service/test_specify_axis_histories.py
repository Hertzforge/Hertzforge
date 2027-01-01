"""One axis of a component from its mapped time histories and tones: the motion each way gives, what is lost
when the axes are run apart, and the routes of a single shaker from there. Every record here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import map_history as mh
from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import how_mapped
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.report import system_lines

from .specify_states import RECORD, ask, done, state
from .test_specify_frf_map import held  # noqa: F401 (a fixture)
from .test_specify_map_history import EVENT, bar, mapped, record  # noqa: F401 (a fixture)
from .test_specify_map_shock import OWN, SHOCKS, derive, service, sources  # noqa: F401 (a fixture)
from .test_specify_map_tones import rigid
from .test_specify_mimo import CONTROLS, CORNERS, TWELVE, found
from .test_specify_sheet_lists import issue, listed

UNIT = np.eye(3)
ARM = CORNERS - CORNERS.mean(axis=0)
#: what the six motions of the middle of the fixture move each foot by
BODY = np.array([[*UNIT['XYZ'.index(d[1])], *(np.cross(UNIT[k], ARM[int(d[0]) - 1])['XYZ'.index(d[1])]
                                              for k in range(3))] for d in TWELVE])


def last_step(p, name=RECORD['derivation']):
    return p[name].steps[-1]


def finding(step, kind):
    (each,) = [each for each in found(step) if each.kind == kind]
    return each


def axis(p, source, **given):
    """What one axis of a source came to; one asked for again is made in the place of the first."""
    done(p, 'take_axis', source=source, **{'component': 'Box', **RECORD, **given})
    (step,) = [each for each in p[RECORD['derivation']].steps if each['operation'] == 'project.take_axis'
               and each['params']['source'] == source and each['params']['axis'] == given['axis']]
    return p[step['produced'][0]['name']]


@pytest.fixture
def feet():
    """The rigid fixture with a shock at its feet, and the same mapped to its six motions."""
    p, _names = state('map')
    six = np.random.default_rng(5).normal(size=(6, 2048))
    p.six, p.truth = six, BODY @ six
    p.add('Moved', record(p.truth, TWELVE))
    done(p, 'make_component_map', component='Box', region='Face', geometry='Fixture', keep=True,
         give='interface', bands='rigid', name='Six')
    mapped(p, 'Moved', 'Six')
    p.named = last_step(p)['produced'][0]['name']
    return p


# ---- histories ----------------------------------------------------------------------------------


@pytest.mark.parametrize('source', ['points', 'motions'])
def test_each_way_gives_the_true_motion_sample_by_sample(feet, source):
    name = 'Moved' if source == 'points' else feet.named
    for k, along in enumerate('XYZ'):
        want = feet.truth[[TWELVE.index(f'{foot}{along}+') for foot in range(1, 5)]]
        each = axis(feet, name, axis=along)
        assert [str(dof) for dof in each.response_dof] == [f'{foot}{along}+' for foot in range(1, 5)]
        np.testing.assert_allclose(each.ordinate, want, atol=1e-9)
        whole = axis(feet, name, axis=along, history_way='reference_point')
        assert [str(dof) for dof in whole.response_dof] == [f'{along}+']
        np.testing.assert_allclose(whole.ordinate[0], feet.six[k], atol=1e-9)
        one = axis(feet, name, axis=along, history_way='point', point='Node 3')
        np.testing.assert_allclose(one.ordinate, want[2:3], atol=1e-9)


def test_the_unit_the_marks_the_band_and_the_windows_go_through(bar):  # noqa: F811
    source = mapped(bar)
    name = last_step(bar)['produced'][0]['name']
    got = axis(bar, name, axis='Z')
    assert set(got.ordinate_dim) == {'acceleration'}
    assert set(got.ordinate_unit) == set(source.ordinate_unit) and None not in got.ordinate_unit
    assert how_mapped(got) == how_mapped(source) and 'measured map' in how_mapped(got)
    assert mh.held_by(source) is not None and mh.held_by(got) == mh.held_by(source)
    assert got.shocks == (EVENT,) and got.source == source.source


def test_what_is_masked_stays_out_and_a_channel_not_read_takes_nothing(feet):
    gone = feet.truth.copy()
    gone[TWELVE.index('1X+'), 700:720] = np.nan
    feet.add('Gap', record(gone, TWELVE))
    across, along = axis(feet, 'Gap', axis='X'), axis(feet, 'Gap', axis='Y')
    assert np.isnan(across.ordinate[0, 700:720]).all() and np.isfinite(across.ordinate[1:]).all()
    assert np.isfinite(along.ordinate).all()
    # the rigid fit of the reference point reads every channel
    whole = axis(feet, 'Gap', axis='X', history_way='reference_point')
    assert np.isnan(whole.ordinate[0, 700:720]).all() and np.isfinite(whole.ordinate[0, :700]).all()


def test_what_cannot_be_given_is_said_with_what_to_do(bar, feet):  # noqa: F811
    up = [CONTROLS.index('6Z+'), CONTROLS.index('23Z+')]
    bar.add('Up', record(bar.truth[up], ['6Z+', '23Z+']))
    bar.add('Elsewhere', record(bar.truth[:3], ['90X+', '90Y+', '90Z+']))
    for p, given, words in (
            (bar, {'source': 'Up', 'axis': 'X'}, 'no interface point in it has a direction along X'),
            (feet, {'source': 'Moved', 'axis': 'X', 'history_way': 'point'}, 'name the interface point'),
            (feet, {'source': 'Moved', 'axis': 'X', 'history_way': 'point', 'point': 'Toe'},
             'Toe is no interface point of Box'),
            (bar, {'source': 'Elsewhere', 'axis': 'Z'}, 'Map the record to the component first')):
        said = ask(p, 'take_axis', component='Box', **given, **RECORD)
        assert said.kind == 'refused' and words in said.said, said.said
    said = ask(feet, 'take_axis', source='Moved', component='Box', axis='X', way='average', **RECORD)
    assert said.kind == 'ok' and 'The way of a matrix is not used' in said.said
    said = ask(feet, 'take_axis', source='Table', component='Box', axis='X', history_way='reference_point',
               **RECORD)
    assert said.kind == 'ok' and 'The way of a waveform is not used' in said.said


def test_what_the_axes_did_together_is_told_with_its_size(feet):
    """A shock equal in three axes at once is the square root of three over any one of them."""
    pulse = np.hanning(200)
    for name, at in (('Together', (0, 0, 0)), ('Apart', (0, 200, 400))):
        move = np.zeros((6, 2048))
        for k, start in enumerate(at):
            move[k, start:start + 200] = pulse
        feet.add(name, record(BODY @ move, TWELVE))
    axis(feet, 'Together', axis='X')
    each = finding(last_step(feet), 'axes_not_together')
    assert each.measured == pytest.approx(20.0 * np.log10(np.sqrt(3.0)), abs=1e-6)
    assert 'timing between the axes' in each.details['sheet'] and '4.8 dB' in each.details['sheet']
    axis(feet, 'Apart', axis='X')
    assert finding(last_step(feet), 'axes_not_together').measured == pytest.approx(0.0, abs=1e-6)


# ---- from a component's environment to a test ------------------------------------------------------


def single(p, **given):
    said = ask(p, 'derive_single_axis', **{'environment': OWN, 'axes': 'Z', 'keep': True, **given})
    assert said.kind == 'ok', said.said
    return said


def along(p, event):
    """The records of the Z axis for an event of the component, and the derivation there."""
    own = f'{OWN} along Z'
    (there,) = [each for each in p[own].events if each['original']['event'] == event]
    name = next(name for name, each in p.items() if type(each).__name__ == 'DerivationRecord'
                and each.environment == own and each.event == there['name'])
    return [each['object'] for each in there['sources']], name


def test_a_shock_and_a_replication_go_to_the_tests_of_one_axis(service):  # noqa: F811
    derive(service)
    shown = single(service, keep=False)
    assert f'{OWN} along Z' not in service
    assert 'timing between the axes' in shown.said and 'happened together' in shown.said
    single(service)
    assert [(each['kind'], each['occurrences']) for each in service[f'{OWN} along Z'].events
            if each['original']['event'] == 'Release'] == [('shock', 6)]
    # the shock's limit over the interface points and the records, as of the Z channels themselves
    records, name = along(service, 'Release')
    assert len(records) == 3
    (limit,) = done(service, 'limit_shocks', source=records[0], more='\n'.join(records[1:]), derivation=name,
                    **SHOCKS)
    for k, each in enumerate(sources(service, 'Release'), 1):
        whole = service[each['object']]
        at = [str(dof) for dof in whole.response_dof]
        service.add(f'Up {k}', record(np.asarray(whole.ordinate)[[at.index('6Z+'), at.index('23Z+')]],
                                      ['6Z+', '23Z+']))
    (direct,) = done(service, 'limit_shocks', source='Up 1', more='Up 2\nUp 3', **SHOCKS)
    np.testing.assert_allclose(service[limit].ordinate, service[direct].ordinate, rtol=1e-6)
    (shaped,) = done(service, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='6Z+', derivation=name)
    assert type(service[shaped]).__name__ == 'ShockSpecification'
    (step,) = [each for each in service[name].steps
               if each['operation'] == 'project.take_axis' and each['produced'][0]['name'] == records[0]]
    assert finding(step, 'axes_not_together').details['facts']['of'] == 'shock'
    # the replication, one waveform to one shaker
    (play,), name = along(service, 'Transport')
    k = [str(each) for each in service[play].response_dof].index('6Z+')
    (reference,) = done(service, 'replication_reference', source=play, records=str(k + 1), taper_s=0.05,
                        derivation=name)
    assert [str(each) for each in service[reference].response_dof] == ['6Z+']
    # it is a mapped record that is played, and says which it was mapped from
    said = str(service[reference].comment[0])
    behind = next(each for each in service['Service'].event('Transport')['sources'])['object']
    assert f'mapped from {behind}, ' in said and 'as measured' not in said
    (step,) = [each for each in service[name].steps if each['operation'] == 'project.take_axis']
    assert finding(step, 'axes_not_together').details['facts']['of'] == 'replication'
    # random with tones has both, each taken by its own way
    both, _name = along(service, 'Cruise')
    assert {type(service[each]).__name__ for each in both} >= {'Psd', 'TimeHistory'}


def of_axis(p, name, made):
    """What the sheet of a specification of one axis says that such a test leaves out, once issued."""
    # the records were not screened, which is accepted of each one mapped, where it was mapped, and then here
    for environment in (OWN, p[name].environment):
        for kept in [each for each in p.values() if type(each).__name__ == 'DerivationRecord'
                     and each.environment == environment]:
            life = p[environment]
            for product in list(p):
                for each in open_findings(p, kept, life, life.event(kept.event), product):
                    if each.kind == 'not_screened':
                        kept.accept(each.finding, 'A. Person', 'Simulated, with no fault in it.')
    issue(p, made, {'derivation': name})
    return listed(p, made, system_lines.OF_AXIS)


def test_the_sheet_of_a_shock_along_one_axis_says_how_much_is_lost_in_simulation(service):  # noqa: F811
    derive(service)
    single(service)
    records, name = along(service, 'Release')
    (limit,) = done(service, 'limit_shocks', source=records[0], more='\n'.join(records[1:]), derivation=name,
                    **SHOCKS)
    (made,) = done(service, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='6Z+', derivation=name)
    lines = of_axis(service, name, made)
    assert lines[0].startswith('- **Known difference.** In simulation, on two families of 24 simulated structures')
    assert 'one pulse made to match' in lines[0] and 'about 6 to 9 dB low' in lines[0]
    assert '8.6 dB on a box family and 6.2 dB on a frame family' in lines[0]
    assert 'not what running the axes in turn loses alone' in lines[0]
    # once, and the line that says what is lost does not say it again
    assert sum('6 to 9 dB' in each for each in lines) == 1
    assert any('timing between the axes' in each for each in lines)


def test_the_sheet_of_a_replication_along_one_axis_says_how_much_is_lost_in_simulation(service):  # noqa: F811
    derive(service)
    single(service)
    (play,), name = along(service, 'Transport')
    at = [str(each) for each in service[play].response_dof].index('6Z+')
    (made,) = done(service, 'replication_reference', source=play, records=str(at + 1), taper_s=0.05,
                   derivation=name)
    lines = of_axis(service, name, made)
    assert lines[0].startswith('- **Known difference.** In simulation, on two families of 24 simulated structures')
    assert 'replayed one axis at a time' in lines[0] and 'about 6 to 7 dB low' in lines[0]
    assert '7.1 dB on a box family and 6.4 dB on a frame family' in lines[0]
    assert 'only part of that, roughly a fifth to a half' in lines[0]
    assert sum('6 to 7 dB' in each for each in lines) == 1
    assert any('happened together' in each for each in lines)


def test_run_again_nothing_is_taken_until_the_way_or_a_record_changes(service):  # noqa: F811
    derive(service)
    single(service)
    counts = {name: len(each.steps) for name, each in service.items()
              if type(each).__name__ == 'DerivationRecord'}

    def done_with(said):
        (view,) = [each for each in said.views if each.get('title') == 'Records']
        at = view['columns'].index('What Is Done')
        return {row[at] for row in view['rows']}

    assert done_with(single(service)) == {'As it is'}
    again = single(service, history_way='point', point='Node 6')
    # a matrix is not taken by the way of a waveform, and stands
    assert done_with(again) == {'Take again', 'As it is'}
    records, _name = along(service, 'Release')
    assert [str(each) for each in service[records[0]].response_dof] == ['6Z+']
    rests = service[f'{OWN} along Z'].rests_on['axis']
    assert (rests['history_way'], rests['point']) == ('point', 'Node 6')
    assert rests['chosen']['point']['by'] == 'person'
    assert done_with(single(service)) == {'As it is'}, 'the way stays where nobody asks for another'
    assert {name: len(each.steps) for name, each in service.items()
            if type(each).__name__ == 'DerivationRecord'} == counts


def test_the_way_is_saved_and_an_axis_of_spectra_alone_says_nothing_of_one(service, tmp_path):  # noqa: F811
    derive(service)
    single(service, history_way='point', point='Node 23')
    service.save(tmp_path / 'kept.hforge')
    back = Project.open(tmp_path / 'kept.hforge')
    assert back[f'{OWN} along Z'].rests_on == service[f'{OWN} along Z'].rests_on
    assert back[f'{OWN} along Z'].rests_on['axis']['point'] == 'Node 23'
    p, _names = state('at component')
    said = ask(p, 'derive_single_axis', environment='Box in Life', axes='Z', keep=True,
               history_way='reference_point')
    assert said.kind == 'ok' and 'the way of a waveform is not used' in said.said
    assert 'history_way' not in p['Box in Life along Z'].rests_on['axis']


# ---- tones --------------------------------------------------------------------------------------


def tones_of(vectors):
    """The rigid fixture with tones mapped to its six motions, and the name of what they came to."""
    p = rigid(vectors)
    done(p, 'map_tones', source='Hums', map='Six', **RECORD)
    return p, last_step(p)['produced'][0]['name']


def test_a_tone_has_the_amplitude_and_phase_of_its_axis_and_the_ellipse_is_told():
    vectors = [(2.0, 2.0, 2.0), (3.0, 3.0j, 0.0)]
    p, name = tones_of(vectors)
    for k, each in enumerate('XYZ'):
        got = axis(p, name, axis=each, history_way='reference_point')
        assert [str(dof) for dof in got.response_dof] == [f'{each}+']
        for tone, vector in zip(got.tones, vectors, strict=True):
            np.testing.assert_allclose(tone.amplitude[:, 0] * np.exp(1j * tone.phase[:, 0]), vector[k],
                                       atol=1e-9)
        assert how_mapped(got) == how_mapped(p[name])
    step = last_step(p)
    first, second = next(each['strongest_tones'] for each in step['quality'] if 'strongest_tones' in each)
    assert first['largest'] == pytest.approx(2.0 * np.sqrt(3.0)) and first['axes'] == pytest.approx([2.0] * 3)
    assert second['largest'] == pytest.approx(3.0), 'two in quadrature make a circle'
    assert finding(step, 'tone_off_the_axes').details['facts']['tones'] == ['Tone 1']
    lost = finding(step, 'axes_not_together').details['sheet']
    assert 'phase between the axes' in lost and 'simulation' not in lost, 'nothing was simulated of tones'


def test_tones_of_the_reference_point_alone_have_no_motion_of_the_points_to_give():
    p, name = tones_of([(2.0, 2.0, 0.0)])
    said = ask(p, 'take_axis', source=name, component='Box', axis='X', **RECORD)
    assert said.kind == 'refused' and 'take the translation of the reference point' in said.said
    said = ask(p, 'take_axis', source=name, component='Box', axis='Z', history_way='reference_point', **RECORD)
    assert said.kind == 'refused' and 'there is no motion along Z to take' in said.said


def test_tones_named_a_source_of_the_components_environment_are_taken_with_the_rest():
    p, name = tones_of([(2.0, 1.0, 0.5)])
    done(p, 'derive_for_component', environment='Life', map='Map', keep=True)
    (event,) = p['Box in Life'].events
    done(p, 'add_environment_source', environment='Box in Life', event=event['name'], source=name,
         source_class='model')
    for _again in range(2):
        said = ask(p, 'derive_single_axis', environment='Box in Life', axes='Y', keep=True,
                   history_way='reference_point')
        assert said.kind == 'ok', said.said
    made = [p[each['object']] for each in p['Box in Life along Y'].events[0]['sources']]
    (tones,) = [each for each in made if type(each).__name__ == 'SineSweepSpecification']
    np.testing.assert_allclose(tones.tones[0].amplitude, 1.0, rtol=1e-9)
    assert len(made) == 2, 'the matrix is there beside them'


def test_a_point_with_no_node_is_given_a_number_of_its_own_and_it_is_said(feet):
    (more,) = done(feet, 'declare_component', name='Box with a toe', geometry='Fixture',
                   interface_points='1\n2\n3\n4\nToe: 0.2, 0.15, 0.1 m')
    got = axis(feet, feet.named, axis='X', component=more)
    assert [str(dof) for dof in got.response_dof] == ['1X+', '2X+', '3X+', '4X+', '5X+']
    assert 'Toe has no node of its own here and is called 5X+' in str(last_step(feet)['quality'])


def test_the_sine_route_reads_a_tone_of_one_axis():
    p, _name = tones_of([(2.0, 1.0, 0.5)])
    ends = np.geomspace(30.0, 60.0, 40)
    dofs = p['Six'].inputs
    x = np.array([(2.0, 1.0, 0.5)['XYZ'.index(dof[-2])] for dof in dofs])
    p.add('Drift', SineSweepSpecification([SineTone(
        'Drift', 0.0, ends, np.tile(x, (40, 1)), [1] * 39, [1.0] * 39, np.zeros((40, len(dofs))))],
        dofs, 'acceleration', 'm/s**2'))
    done(p, 'map_tones', source='Drift', map='Six', **RECORD)
    axis(p, last_step(p)['produced'][0]['name'], axis='Y', history_way='reference_point')
    tone = last_step(p)['produced'][0]['name']
    (limit,) = done(p, 'limit_sines', source=tone, statistic='envelope', **RECORD)
    np.testing.assert_allclose(np.abs(np.atleast_2d(p[limit].ordinate)), 1.0, rtol=1e-6)
