"""The split of a span between the routes that Make Map to Component suggests, using it in one act,
and the two routes it ends with: the nearest gauge as it is, and the zone's level. Every matrix here
is simulated."""

from __future__ import annotations

import copy
import itertools

import numpy as np
import pytest

from hertzforge.core import component_map as cm
from hertzforge.core.component_map import ComponentMap
from hertzforge.core.data import HARDWARE
from hertzforge.core.environment import how_mapped, marks_of

from .specify_clients import Client
from .specify_states import RECORD, ask, done, state
from .test_specify_map_check import bar  # noqa: F401  (a fixture)
from .test_specify_mimo import CONTROLS, FIELD_F, GAUGES, found, last, matrix_of, psd_of, response

BOX = {'component': 'Box', 'region': 'Face', 'geometry': 'Bar', 'give': 'interface_points'}
SHAPED = {**BOX, 'shapes': 'Bar Modes'}
CHECKED = {**SHAPED, 'check': 'Field', 'allowed_db': 3.0}


def made(p, name, **given):
    (added,) = done(p, 'make_component_map', name=name, keep=True, **given)
    return p[added]


def whole(held, end=None):
    """Whether the bands cover every line from 0 Hz to the `end` of the data with nothing between them."""
    spans = [(each['low'], each['high']) for each in held.bands]
    return spans[0][0] == 0.0 and spans[-1][1] == end and all(
        a[1] == b[0] for a, b in itertools.pairwise(spans))


def routes(held):
    return list(dict.fromkeys(each['route'] for each in held.bands))


def test_the_split_suggested_is_made_in_one_act_and_leaves_no_line_empty(bar):  # noqa: F811
    p = bar
    held = made(p, 'Split', bands='suggested', **CHECKED)
    assert whole(held, FIELD_F[-1]) and routes(held) == ['rigid', 'modal', 'nearest']
    assert [each['chosen'] for each in held.bands] == [{'by': 'default'}] * len(held.bands)
    assert all(each['why'] for each in held.bands)
    # the rigid body to the share of the first mode for a model nobody has checked
    first = p['Bar Modes'].frequency[p['Bar Modes'].frequency > 1.0].min()
    assert 0.99 * 0.31 * first < held.bands[0]['high'] <= 0.31 * first
    edges = [each['high'] for each in held.bands[:-1]]
    assert len(edges) > 3 and all(float(f'{each:.3g}') == each for each in edges)
    # mode shapes to where the check stops passing, and no farther
    status = [each['conditions']['left_out_check']['status'] for each in held.bands
              if each['route'] == 'modal']
    assert set(status) == {'pass'}
    assert 'failed with each point of gauges left out' in held.bands[-1]['why']
    assert held.read('check')['name'] == 'Field', 'it was chosen by that check, and says so'
    assert ComponentMap.from_dict(held.as_dict(), held.arrays()) == held
    (name,) = done(p, 'map_to_component', source='Field', map='Split', **RECORD)
    assert p[name].abscissa.size == FIELD_F.size


@pytest.mark.parametrize('given, expected', [
    ({}, ['rigid', 'nearest']),                                 # no shapes: a mode typed
    ({'geometry': ''}, ['zone']),                               # nothing says where a gauge is
    ({'first_mode': None}, ['nearest']),                        # nothing says how far up it holds
    ({'give': 'interface'}, ['rigid', 'zone']),               # no gauge senses a rotation
])
def test_with_less_to_go_on_the_span_is_still_whole(bar, given, expected):  # noqa: F811
    held = made(bar, 'Less', bands='suggested', **{**BOX, 'first_mode': 700.0, **given})
    assert whole(held) and routes(held) == expected
    if expected[0] == 'rigid':
        assert held.bands[0]['high'] == pytest.approx(350.0)
        assert 'an estimate' in held.bands[0]['why'] and 'In simulation' in held.bands[0]['why']
        assert 'one family of structures only' in held.bands[0]['why']


def test_with_no_band_typed_the_split_is_shown_with_its_reasons_and_can_be_typed(bar):  # noqa: F811
    said = ask(bar, 'make_component_map', **{**BOX, 'first_mode': 700.0}).said
    assert '0-350: rigid' in said and '350-: nearest' in said
    held = made(bar, 'Typed', bands='0-350: rigid\n350-: nearest', first_mode=700.0, **BOX)
    ours = made(bar, 'Taken', bands='suggested', first_mode=700.0, **BOX)
    for one, two in zip(held.bands, ours.bands, strict=True):
        assert (one['low'], one['high'], one['route']) == (two['low'], two['high'], two['route'])
        np.testing.assert_array_equal(one['matrix'], two['matrix'])
        assert one['chosen']['by'] == 'person' and two['chosen']['by'] == 'default'


def test_a_band_typed_by_hand_stands_and_the_suggestion_fills_the_rest(bar):  # noqa: F811
    held = made(bar, 'Mine', bands='300-500: rigid\nsuggested', first_mode=700.0, **BOX)
    (mine,) = [each for each in held.bands if each['chosen']['by'] == 'person']
    assert (mine['low'], mine['high'], mine['route'], mine['why']) == (300.0, 500.0, 'rigid', '')
    assert whole(held)
    assert [(each['low'], each['high'], each['route']) for each in held.bands] == [
        (0.0, 300.0, 'rigid'), (300.0, 500.0, 'rigid'), (500.0, None, 'nearest')]
    # a stated level typed by a person too
    held = made(bar, 'Stated', bands='suggested\n1000-2000: stated 0.01 g^2/Hz', first_mode=700.0,
                basis='As the last test', **BOX)
    assert whole(held) and [each['route'] for each in held.bands] == [
        'rigid', 'nearest', 'stated', 'nearest']


def levels(matrix):
    return np.real(np.einsum('kii->ki', matrix))


def test_a_zones_level_is_the_highest_of_its_gauges_with_no_coherence_and_not_measured(bar):  # noqa: F811
    p = bar
    made(p, 'Zone', bands='300-900: rigid\n900-3000: zone', **BOX)
    (name,) = done(p, 'map_to_component', source='Field', map='Zone', **RECORD)
    got, field = matrix_of(p[name], len(CONTROLS)), levels(matrix_of(p['Field'], len(GAUGES)))
    f = p[name].abscissa
    at = f >= 900.0
    for k, target in enumerate(CONTROLS):
        same = [j for j, each in enumerate(GAUGES) if each[-2] == target[-2]]
        np.testing.assert_allclose(levels(got)[at, k], field[:, same].max(axis=1)[FIELD_F >= 900.0],
                                   rtol=1e-9)
    apart = ~np.eye(len(CONTROLS), dtype=bool)
    assert not np.abs(got[at][:, apart]).any()
    assert np.abs(got[~at][:, apart]).any(), 'the rigid band has its coherence'
    assert marks_of(p[name])['predicted']
    assert 'reached by the zone\'s level 900 to 3000 Hz' in how_mapped(p[name])


def test_the_nearest_gauge_is_taken_as_it_is_and_named(bar):  # noqa: F811
    p = bar
    held = made(p, 'Near', bands='nearest', **BOX)
    xyz = dict(zip(p['Bar'].node_id, np.asarray(p['Bar'].node_xyz), strict=True))
    nodes = sorted({int(each[:-2]) for each in GAUGES})
    (name,) = done(p, 'map_to_component', source='Field', map='Near', **RECORD)
    got, field = matrix_of(p[name], len(CONTROLS)), matrix_of(p['Field'], len(GAUGES))
    picked = []
    for target in CONTROLS:
        away = {n: np.linalg.norm(xyz[n] - xyz[int(target[:-2])]) for n in nodes}
        gauge, said = held.bands[0]['conditions']['nearest'][target]
        assert away[int(gauge[:-2])] == pytest.approx(min(away.values())) == pytest.approx(said)
        assert gauge[-2:] == target[-2:]
        picked.append(GAUGES.index(gauge))
    np.testing.assert_allclose(got, field[:, picked][:, :, picked], rtol=1e-9)
    assert 'reached by the nearest gauge' in how_mapped(p[name])
    gauge = held.bands[0]['conditions']['nearest'][CONTROLS[0]][0]
    said = ask(p, 'make_component_map', bands='nearest', **BOX).said
    assert f'{CONTROLS[0]} from {gauge}' in said


def test_a_level_taken_alone_has_its_mark_and_its_note(bar):  # noqa: F811
    p = bar
    made(p, 'Alone', bands='300-900: nearest\n900-3000: zone', **BOX)
    done(p, 'map_to_component', source='Field', map='Alone', **RECORD)
    held = [each for each in found(last(p)) if each.kind == 'rests_on_level_alone']
    assert [each.details['facts']['route'] for each in held] == ['nearest', 'zone']
    assert {each.severity for each in held} == {'note'} and not any(x.person_only for x in held)
    assert 'the level of the nearest gauge' in held[0].details['sheet']


def test_an_agent_may_take_the_suggestion_and_a_zones_level(bar):  # noqa: F811
    agent = Client(bar, 'Helper', 1)
    given = {**CHECKED, 'keep': True}
    assert agent.op('make_component_map', bands='suggested', name='Its', **given).ok
    assert [each['chosen'] for each in bar['Its'].bands] == [{'by': 'default'}] * len(bar['Its'].bands)
    assert agent.op('make_component_map', bands='zone', name='Level', **given).ok


def test_mode_shapes_are_not_suggested_past_the_last_of_them(bar):  # noqa: F811
    """With no check to stop them, they go to the last mode, and the nearest gauge goes on."""
    held = made(bar, 'Open', bands='suggested', **SHAPED)
    assert routes(held) == ['rigid', 'modal', 'nearest'] and whole(held)
    top = float(bar['Bar Modes'].frequency.max())
    assert 0.99 * top < held.bands[-1]['low'] <= top
    want = response(bar['Bar Modes'], CONTROLS)
    bar.add('Wide', psd_of(FIELD_F, response(bar['Bar Modes'], GAUGES), GAUGES))
    (name,) = done(bar, 'map_to_component', source='Wide', map='Open', **RECORD)
    off = 10.0 * np.log10(levels(matrix_of(bar[name], len(CONTROLS))) / levels(want))
    assert np.sqrt((off[FIELD_F < 1700.0] ** 2).mean()) < 3.0, 'in dB, simulated'


@pytest.mark.parametrize('hz, edge', [
    (60.2728, 60.2), (2571.39, 2570.0), (120.0, 120.0), (0.98765, 0.987), (999.99, 999.0), (0.0, 0.0)])
def test_an_edge_has_three_figures_and_is_never_past_what_supports_it(hz, edge):
    assert cm.edge_under(hz) == pytest.approx(edge) and cm.edge_under(hz) <= hz


@pytest.mark.parametrize('route, given', [('modal', SHAPED), ('rigid', {**BOX, 'first_mode': 9000.0})])
def test_the_last_band_suggested_ends_where_the_field_records_do(bar, route, given):  # noqa: F811
    """The shapes go to 4086 Hz and the field record named to 3000 Hz."""
    held = made(bar, 'To the End', bands='suggested', records='Field', **given)
    assert whole(held, FIELD_F[-1]) and held.bands[-1]['route'] == route
    shown = ask(bar, 'make_component_map', records='Field', **given).said
    assert f'-{FIELD_F[-1]:.6g}: {route}' in shown
    # and a span somebody typed the end of is theirs
    typed = made(bar, 'Theirs', bands='100-3500: suggested', records='Field', **given)
    assert typed.bands[-1]['high'] == 3500.0


def test_the_state_the_requests_are_tried_on_takes_the_suggestion():
    p, _names = state('map')
    held = made(p, 'Feet', component='Box', region='Face', geometry='Fixture', bands='suggested',
                give='interface_points', first_mode=200.0)
    # three of the feet are gauges and the fourth is not
    assert whole(held) and routes(held) == ['rigid', 'nearest']


def test_the_first_mode_of_a_tests_shapes_holds_the_rigid_body_to_half_of_it(bar):  # noqa: F811
    """And that of a model nobody has checked to 0.31, by what the set says of itself. An agent's
    word that a silent set is a test's does not raise it."""
    p = bar
    p.add('Hardware', copy.deepcopy(p['Bar Modes']))
    p['Hardware'].comment, p['Hardware'].source = [''] * p['Hardware'].num_shapes, HARDWARE
    p.add('Silent', copy.deepcopy(p['Hardware']))
    p['Silent'].source = 'SIM'
    p.add('Expanded', copy.deepcopy(p['Silent']))
    p['Expanded'].comment = ['expanded to model DOFs'] * p['Expanded'].num_shapes
    first = p['Bar Modes'].frequency[p['Bar Modes'].frequency > 1.0].min()

    def elastic(client, name, **given):
        made = client.op('make_component_map', component='Box', region='Face', geometry='Bar',
                         give='interface_points', bands='300-3000: rigid', keep=True,
                         name=f'By {name}', shapes=name, **given)
        assert made.ok, made.said
        held = p[made.added[0]].elastic
        assert held.hz == pytest.approx(first)
        return held

    person, agent = Client(p), Client(p, 'Helper', 1)
    for client, name, given, share, words in (
            (person, 'Hardware', {}, 0.50, "from a test's shapes"),
            (person, 'Expanded', {}, 0.50, "from a test's shapes"),
            (agent, 'Hardware', {}, 0.50, "from a test's shapes"),
            (person, 'Bar Modes', {}, 0.31, 'from a model nobody has checked'),
            (person, 'Silent', {}, 0.31, 'from a model nobody has checked'),
            (person, 'Silent', {'shapes_of': 'test'}, 0.50, "from a test's shapes"),
            (agent, 'Silent', {'shapes_of': 'test'}, 0.31, 'from a model nobody has checked')):
        held = elastic(client, name, **given)
        assert (held.share, held.said) == (share, words), (name, given)
        assert held.holds_to == pytest.approx(share * first)
