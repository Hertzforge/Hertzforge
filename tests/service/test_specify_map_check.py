"""A map to a component held against a lab test: the error it reports against one that is known, what
it says the check rests on, and how far what it found goes. Every matrix here is simulated."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge.core import table_coordinates as tc
from hertzforge.core.component_map import ComponentMap, rigid_error
from hertzforge.core.environment import how_mapped
from hertzforge.core.geometry import Geometry
from hertzforge.service import show

from .specify_clients import Client
from .specify_states import RECORD, ask, done, state
from .test_specify_component_map import KEPT, matrix
from .test_specify_mimo import (
    CONTROLS,
    CORNERS,
    FIELD_F,
    GAUGES,
    F,
    G,
    density,
    found,
    last,
    psd_of,
    response,
)
from .test_specify_modal_map import BANDS
from .test_specify_modal_map import KEPT as MODAL

CHECK = 'check_component_map'
SPLIT = '20-100: rigid\n100-200: rigid'
#: the kinds a check raises
OF_CHECK = {'map_check_failed', 'map_checked_on_own_data', 'map_chosen_on_check'}


def bends(p, by, name='Bends'):
    """The rigid fixture, simulated, with its fourth foot moving `by` times as much in Z from 100 Hz
    up: a structure that bends there, by a known amount."""
    s, dofs = matrix(p, 'Table')
    much = np.ones((F.size, len(dofs)))
    much[F >= 100.0, dofs.index('4Z+')] = by
    p.add(name, psd_of(F, s / G ** 2 * much[:, :, None] * much[:, None, :], dofs))
    return name


@pytest.fixture
def feet():
    """A map from three feet of a fixture to all four, in two rigid bands."""
    p, _names = state('map')
    done(p, 'make_component_map', give='interface_points', bands=SPLIT, name='Two', **KEPT)
    return p


@pytest.fixture
def bar():
    """A bar with its modes, a component on nodes 6 and 23, and a lab test that gauges both."""
    p, _names = state('field')
    done(p, 'declare_component', name='Box', geometry='Bar', interface_points='6\n23')
    done(p, 'declare_region', name='Face', channels='\n'.join(GAUGES))
    dofs = [*GAUGES, *CONTROLS]
    p.add('Lab', psd_of(FIELD_F, response(p['Bar Modes'], dofs), dofs))
    return p


def checked(p, name='Two', **given):
    said = ask(p, CHECK, map=name, **given)
    assert said.kind == 'ok', said.said
    return p[name].checks[-1], said.said


def kinds(found_):
    return {each.kind for each in found_}


def test_a_structure_that_bends_is_reported_at_the_point_and_by_the_amount_it_bends(feet):
    """The foot moves twice as much as the rigid body says from 100 Hz: 20 log10 of 2, 6.02 dB."""
    check, said = checked(feet, against=bends(feet, 2.0))
    wrong = [each for each in check['bands'] if each['low'] >= 100.0]
    right = [each for each in check['bands'] if each['high'] <= 100.0]
    assert wrong and right and check['status'] == 'in part'
    for each in wrong:
        assert each['worst_point'] == '4Z+' and each['holds'] is False
        assert each['worst_db'] == pytest.approx(20.0 * np.log10(2.0), abs=1e-6)
        at = next(one for one in each['points'] if one['point'] == '4Z+')
        assert at['mean_db'] == pytest.approx(-20.0 * np.log10(2.0), abs=1e-6)
        assert each['median_db'] == pytest.approx(0.0, abs=1e-6)
    assert all(each['worst_db'] < 1e-6 and each['holds'] for each in right)
    # the feet the map reads are no check of it
    assert check['points'] == ['4X+', '4Y+', '4Z+']
    assert 'misses what the lab measured in 100 to 200 Hz: 6.02 dB at 4Z+' in said
    assert 'It holds in 20 to 100 Hz' in said and 'points the map never saw' in said


def test_on_a_bar_with_modes_the_error_is_the_one_worked_out_by_hand(bar):
    """The rigid body fitted to the gauges by least squares, with the arithmetic written out, against
    the simulated motion at the interface."""
    done(bar, 'make_component_map', component='Box', region='Face', geometry='Bar', bands='rigid',
         give='interface_points', name='Stiff', keep=True)
    check, _said = checked(bar, 'Stiff', against='Lab')
    xyz = dict(zip(bar['Bar'].node_id, np.asarray(bar['Bar'].node_xyz), strict=True))

    def body(dofs):
        unit = np.eye(3)
        return np.array([[*unit['XYZ'.index(d[-2])], *(np.cross(unit[k], xyz[int(d[:-2])])[
            'XYZ'.index(d[-2])] for k in range(3))] for d in dofs])

    t = body(CONTROLS) @ np.linalg.pinv(body(GAUGES))
    s = response(bar['Bar Modes'], GAUGES)
    got = np.real(np.einsum('ka,fab,kb->fk', t, s, t))
    want = np.real(np.einsum('fkk->fk', response(bar['Bar Modes'], CONTROLS)))
    error = 10.0 * np.log10(got / want)
    for k, band in enumerate(check['bands']):
        top = FIELD_F <= band['high'] if k + 1 == len(check['bands']) else FIELD_F < band['high']
        rms = np.sqrt((error[(FIELD_F >= band['low']) & top] ** 2).mean(axis=0))
        assert [each['rms_db'] for each in band['points']] == pytest.approx(list(rms), abs=1e-6)
        assert band['worst_db'] == pytest.approx(rms.max(), abs=1e-6)
    assert check['status'] == 'failed' and check['bands'][-1]['worst_db'] > 10.0


def test_the_error_in_coherence_and_phase_is_of_the_pairs(feet):
    """The foot's X turned a quarter cycle against the others, and its Y made of nothing else's."""
    s, dofs = matrix(feet, 'Table')
    x, y = dofs.index('4X+'), dofs.index('4Y+')
    turn = np.ones(len(dofs), dtype=complex)
    turn[x] = 1j
    s = np.conj(turn)[None, :, None] * s * turn[None, None, :]
    level = s[:, y, y].copy()
    s[:, y, :] = s[:, :, y] = 0.0
    s[:, y, y] = level
    feet.add('Turned', psd_of(F, s / G ** 2, dofs))
    check, _said = checked(feet, against='Turned')
    for band in check['bands']:
        at = {each['point']: each for each in band['points']}
        assert band['worst_db'] < 1e-6, 'every level is right'
        assert at['4X+']['phase_error_deg'] == pytest.approx(90.0, abs=1e-6)
        assert at['4Y+']['phase_error_deg'] is None, 'the lab has no cross term with it'
        assert at['4Y+']['coherence_error'] > 0.1


def test_a_map_checked_on_the_data_it_was_fitted_to_says_so(bar):
    test = copy.deepcopy(bar['Bar Modes'])
    test.comment = ['expanded to model DOFs'] * test.num_shapes
    bar.add('Test Shapes', test)
    bar.add('Second Lab', copy.deepcopy(bar['Lab']))
    bar['Second Lab'].ordinate = bar['Second Lab'].ordinate * 1.5
    done(bar, 'make_component_map', **{**MODAL, 'shapes': 'Test Shapes', 'bands': BANDS})
    for given, own, words in (
            ({}, False, 'Which run the map\'s shapes were fitted to is not recorded'),
            ({'fitted_on': 'Lab'}, True, 'checked on its own data'),
            ({'fitted_on': 'Second Lab'}, False,
             'fitted on Second Lab, and the map was checked on Lab')):
        check, said = checked(bar, 'Modal', against='Lab', **given)
        assert check['own_data'] is own and words in check['rests_on'] and words in said
        assert ('map_checked_on_own_data' in kinds(bar['Modal'].findings('Modal'))) is own
        assert check['status'] == 'passed', 'it is far under a limit either way'
    assert 'needs its time history, and is not built' in checked(
        bar, 'Modal', against='Lab', fitted_on='Lab')[0]['rests_on']


def test_a_map_whose_gauges_were_left_out_of_a_matrix_says_so_where_that_checks_it(bar):
    done(bar, 'make_component_map', check='Lab', allowed_db=3.0, **{**MODAL, 'bands': BANDS})
    check, _said = checked(bar, 'Modal', against='Lab')
    assert check['own_data'] and check['chosen_on_it']
    assert {'map_checked_on_own_data', 'map_chosen_on_check'} <= kinds(bar['Modal'].findings('Modal'))
    bar.add('Second Lab', psd_of(FIELD_F, 1.5 * response(bar['Bar Modes'], [*GAUGES, *CONTROLS]),
                                 [*GAUGES, *CONTROLS]))
    check, _said = checked(bar, 'Modal', against='Second Lab')
    assert not (check['own_data'] or check['chosen_on_it'])


def test_a_good_fit_at_the_gauges_is_not_said_to_show_the_interface(feet):
    """The gauges are rigid and the fourth foot is not, so the fit sees nothing."""
    check, said = checked(feet, against=bends(feet, 4.0))
    assert check['rigid'][1]['gauges']['share'] < 1e-9 and check['status'] == 'in part'
    assert 'does not show the motion is right where there is no gauge' in said


def test_the_shapes_say_how_far_the_interface_leaves_the_gauges_rigid_motion(bar):
    """By the shapes that made the simulated lab test, the error of the rigid map at its worst point
    is the one the check measures there."""
    done(bar, 'make_component_map', component='Box', region='Face', geometry='Bar', bands='rigid',
         give='interface_points', name='Stiff', shapes='Bar Modes', keep=True)
    check, _said = checked(bar, 'Stiff', against='Lab')
    s = response(bar['Bar Modes'], [*GAUGES, *CONTROLS])
    held = bar['Stiff']
    for part in check['rigid'][0]['by_shapes']:
        here = (FIELD_F >= part['low']) & (FIELD_F <= part['high'])
        got = np.einsum('ka,fab,kb->k', held.bands[0]['matrix'], s[here][:, :24, :24],
                        held.bands[0]['matrix']).real
        want = np.einsum('fkk->k', s[here][:, 24:, 24:]).real
        off = dict(zip(CONTROLS, 10.0 * np.log10(got / want), strict=True))
        assert part['worst_db'] == pytest.approx(off[part['worst_point']], abs=0.01)
        assert abs(part['worst_db']) == pytest.approx(max(map(abs, off.values())), abs=0.01)


def test_the_interfaces_motions_are_checked_by_the_points_the_map_does_not_read(feet):
    """Three points of the interface beside the gauges, all on one rigid body, and then the same
    points moving half as much as it."""
    xyz = np.vstack([CORNERS, [(0.1, 0.1, 0.2), (0.3, 0.1, 0.25), (0.2, 0.25, 0.2)]])
    drawn = Geometry(node_id=np.arange(1, 8), node_xyz=xyz)
    drawn.length_unit = 'm'
    feet.add('Seven', drawn)
    dofs = [f'{n}{a}+' for n in range(1, 8) for a in 'XYZ']
    unit, arm = np.eye(3), xyz - xyz[4:].mean(axis=0)
    a = np.array([[*unit['XYZ'.index(d[1])], *(np.cross(unit[k], arm[int(d[0]) - 1])[
        'XYZ'.index(d[1])] for k in range(3))] for d in dofs])
    motion = density(6, 11)
    done(feet, 'declare_component', name='Upper', geometry='Seven', interface_points='5\n6\n7')
    done(feet, 'make_component_map', component='Upper', region='Face', geometry='Seven',
         give='interface', bands='rigid', name='Six', keep=True)
    for by, off in ((1.0, 0.0), (0.5, 20.0 * np.log10(2.0))):
        much = np.r_[np.ones(12), np.full(9, by)]
        name = feet.add('Run', psd_of(F, a @ motion @ a.T * np.outer(much, much), dofs))
        check, _said = checked(feet, 'Six', against=name)
        assert check['points'] == list(tc.MOTIONS)
        for band in check['bands']:
            assert [each['mean_db'] for each in band['points']] == pytest.approx([off] * 6, abs=1e-5)


def test_a_lab_test_with_nothing_at_the_component_still_says_what_it_can(feet):
    s, dofs = matrix(feet, 'Table')
    feet.add('Three', psd_of(F, s[:, :9, :9] / G ** 2, dofs[:9]))
    feet.add('Quiet', psd_of(F, s / G ** 2 / 100.0, dofs))
    check, said = checked(feet, against='Three', records='Quiet')
    assert check['status'] == 'not judged' and 'Not checked at the component' in said
    assert check['levels'][0]['median_db'] == pytest.approx(20.0, abs=1e-6)
    assert 'it is another condition' in said
    assert not OF_CHECK & kinds(feet['Two'].findings('Two'))


def test_a_check_is_held_by_the_map_through_a_file_and_a_rename(feet):
    before = feet['Two'].sha256
    checked(feet, against=bends(feet, 2.0))
    held = feet['Two']
    assert held.sha256 != before and held.checks[0]['with']['name'] == 'Bends'
    assert ComponentMap.from_dict(held.as_dict(), held.arrays()) == held
    odd = held.as_dict()
    odd['checks'][0]['later'] = 1
    with pytest.raises(ValueError, match='later'):
        ComponentMap.from_dict(odd, held.arrays())
    feet.rename('Bends', 'Shaker Run')
    assert feet['Two'].checks[0]['with']['name'] == 'Shaker Run'


def test_a_saved_map_opens_with_its_bands_and_its_last_check_against_each_lab_test(feet):
    def opened():
        views, notes = show._alone(feet, 'Two', [])
        assert not notes
        return {each['title']: each['rows'] for each in views}
    rows = {row['label']: row['value'] for row in opened()['Two']}
    assert rows['Checked'] == 'Not checked against a lab test' and rows['Component'] == 'Box'
    assert [row[:2] for row in opened()['Bands']] == [['20 to 100 Hz', 'Rigid body'], ['100 to 200 Hz', 'Rigid body']]
    checked(feet, against=bends(feet, 2.0))
    held = opened()
    assert [row[-1] for row in held['Against Bends: By Band']] == [
        {True: 'Yes', False: 'No'}[each['holds']] for each in feet['Two'].checks[-1]['bands']]
    rows = {row['label']: row['value'] for row in held['Two']}
    assert '6.02 dB at 4Z+' in rows['Checked against Bends'] and 'Checked' not in rows


def test_what_a_check_found_goes_with_the_map_and_stops_nothing(feet):
    checked(feet, against=bends(feet, 2.0))
    (name,) = done(feet, 'map_to_component', source='Table', map='Two', **RECORD)
    held = found(last(feet))
    (miss,) = [each for each in held if each.kind == 'map_check_failed']
    assert miss.channel_name == '4Z+' and miss.bands[0][0] == pytest.approx(100.0)
    assert 'up to 6.02 dB, at 4Z+' in miss.details['sheet']
    assert not any(each.person_only for each in held)
    assert {each.severity for each in held} <= {'look', 'note'}
    # and a reference made from the mapped matrix says so again, from its mark
    done(feet, 'derive_reference_matrix', source=name, exponent=7.0, service_seconds=60.0,
         test_seconds=60.0, margin_db=0.0, **RECORD)
    (rests,) = [each for each in found(last(feet)) if each.kind == 'rests_on_mapping']
    assert '6.02 dB at 4Z+' in rests.effect
    assert 'reached by a rigid-body map' in how_mapped(feet[name])
    # over a band where the map held, there is nothing to say
    assert 'map_check_failed' not in kinds(feet['Two'].findings('Two', 20.0, 90.0))


def test_what_the_use_of_a_map_rests_on_is_in_the_step(bar):
    """A rigid band past the one suggested, whose interface is far off, and modal bands above it that
    were checked with the matrix they were chosen by, and in the last band with none."""
    done(bar, 'make_component_map', check='Lab', allowed_db=0.001, **{
        **MODAL, 'geometry': 'Bar', 'nearest': 4,
        'bands': '300-900: rigid\n900-1800: modal\n1800-3000: modal'})
    checked(bar, 'Modal', against='Lab')
    done(bar, 'map_to_component', source='Field', map='Modal', **RECORD)
    held = {each.kind: each for each in found(last(bar))}
    assert {'rigid_band_past', 'rigid_reach_past_studied', 'modal_band_not_checked',
            'map_check_failed', 'map_checked_on_own_data', 'map_chosen_on_check'} <= set(held)
    assert not any(each.person_only or each.severity == 'blocking' for each in held.values())
    # the sheet and the map's own table say one thing of how far the interface is
    far = 'only one family of structures was simulated'
    assert far in held['rigid_reach_past_studied'].details['sheet'] and far in str(
        [each['conditions'] and rigid_error(each['conditions']) for each in bar['Modal'].bands
         if each['route'] == 'rigid'])
    past = held['rigid_band_past']
    # the first mode is the model's own, which moves with the element it is solved with
    first = bar['Bar Modes'].frequency[bar['Bar Modes'].frequency > 1.0].min()
    assert (past.measured, past.limit) == pytest.approx((900.0, 0.31 * first), rel=1e-4)
    assert all(each.details['sheet'].endswith('.') for kind, each in held.items()
               if kind.startswith(('map_', 'rigid_', 'modal_')))


def test_an_agent_checks_a_map_at_plan_and_the_check_says_it_did(feet):
    bends(feet, 2.0)
    assert not Client(feet, 'Helper', 0).op(CHECK, map='Two', against='Bends').ok
    assert Client(feet, 'Helper', 1).op(CHECK, map='Two', against='Bends').ok
    (check,) = feet['Two'].checks
    assert check['chosen']['by'] == 'agent' and check['chosen']['name'] == 'Helper'
