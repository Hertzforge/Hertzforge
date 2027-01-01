"""The modal route of a map to a component: that it is the matrix Map Field to Control Points uses,
what it recovers of a motion that is known, whose shapes its mark names, and how it was checked.
Every matrix here is simulated."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core import field_to_lab as ftl
from hertzforge.core import table_coordinates as tc
from hertzforge.core.data import HARDWARE
from hertzforge.core.environment import PREDICTED, how_mapped, marks_of
from hertzforge.core.shapes import ShapeSet
from hertzforge.core.transform import matrix_at

from .specify_states import RECORD, ask, done, state
from .test_specify_mimo import (
    CONTROLS,
    FIELD_F,
    GAUGES,
    MAPPED,
    G,
    last,
    local,
    matrix_of,
    psd_of,
    response,
)

BANDS = '300-900: modal\n900-1800: modal\n1800-3000: modal'
KEPT = {'component': 'Box', 'region': 'Face', 'shapes': 'Bar Modes', 'nearest': 10, 'keep': True,
        'give': 'interface_points', 'name': 'Modal'}
#: five points, fifteen gauges: with one left out, just the twelve modes there are
FEW = [f'{n}{a}+' for n in (1, 10, 20, 25, 36) for a in 'XYZ']


@pytest.fixture
def held():
    """A bar with its modes, a field matrix at eight points, and a component on nodes 6 and 23."""
    p, _names = state('field')
    done(p, 'declare_component', name='Box', geometry='Bar', interface_points='6\n23')
    done(p, 'declare_region', name='Face', channels='\n'.join(GAUGES))
    done(p, 'declare_region', name='Few', channels='\n'.join(FEW))
    return p


def made(p, **given):
    (name,) = done(p, 'make_component_map', **{**KEPT, 'bands': BANDS, **given})
    return name


def mapped(p, name, source='Field'):
    (added,) = done(p, 'map_to_component', source=source, map=name, **RECORD)
    return added


def levels(matrix):
    return np.real(np.einsum('kii->ki', matrix))


def off_db(got, want):
    return np.abs(10.0 * np.log10(levels(got) / levels(want)))


@pytest.mark.parametrize('nearest, top', [(10, 3000.0), (3, 880.0)])
def test_the_product_is_the_one_map_field_to_control_points_makes(held, nearest, top):
    """With every mode, and with some, where that operation stops at the band its check fails in."""
    ours = held[mapped(held, made(held, nearest=nearest))]
    (theirs,) = done(held, 'expand_field', **{**MAPPED, 'nearest': nearest, **RECORD})
    a, b = matrix_of(ours, 6), matrix_of(held[theirs], 6)
    assert list(dict.fromkeys(ours.response_dof)) == CONTROLS
    f = held[theirs].abscissa
    assert f[-1] == top
    np.testing.assert_allclose(ours.abscissa[:f.size], f)
    a = a[:f.size]
    np.testing.assert_allclose(a, b, rtol=0, atol=1e-10 * np.abs(b).max())
    assert off_db(a, b).max() < 1e-6


def test_a_few_gauges_and_exact_shapes_give_the_motion_where_none_is_and_too_few_modes_do_not(held):
    want = response(held['Bar Modes'], CONTROLS)
    right = matrix_of(held[mapped(held, made(held, region='Few'))], 6)
    wrong = matrix_of(held[mapped(held, made(held, region='Few', nearest=1, name='One'))], 6)
    assert off_db(right, want).max() < 0.01, 'in dB, each channel and line'
    assert np.sqrt((off_db(wrong, want) ** 2).mean()) > 3.0, 'in dB, over all of them'
    assert held['Modal'].bands[0]['conditions']['mode_count'] == 12
    assert held['One'].bands[0]['conditions']['mode_count'] == 7


def test_what_a_band_was_fitted_with_is_held_with_it(held):
    band = held[made(held)].bands[0]
    shapes = held['Bar Modes']
    modes = np.where(shapes.frequency < 1.0, 0.0, shapes.frequency)
    fit, matrix = ftl.band_map(matrix_at(shapes, GAUGES).values, matrix_at(shapes, CONTROLS).values,
                               modes, 300.0, 900.0, ftl.ModeRule(nearest=10))
    said = band['conditions']
    np.testing.assert_array_equal(band['matrix'], matrix)
    assert said['channel_count'] == 24 and said['mode_count'] == len(fit.modes) == 12
    assert said['condition'] == pytest.approx(fit.condition)
    assert [said['gain_at'][each] for each in CONTROLS] == pytest.approx(list(fit.target_gain))
    assert said['regularized'] is None and said['stretched'] == []


def test_the_mark_says_whose_shapes_and_never_that_it_was_measured(held):
    p = held
    assert how_mapped(p[mapped(p, made(p))]).startswith(
        'reached by a modal map (model shapes) 300 to 900 Hz')
    # what Expand to Model DOFs leaves on a test's shapes: a model's label, and its own comment
    test = copy.deepcopy(p['Bar Modes'])
    test.comment = ['expanded to model DOFs'] * test.num_shapes
    p.add('Test Shapes', test)
    fitted = copy.deepcopy(p['Bar Modes'])
    fitted.comment, fitted.source = [''] * fitted.num_shapes, HARDWARE
    p.add('Fitted Shapes', fitted)
    silent = copy.deepcopy(fitted)
    silent.source = None
    p.add('Silent Shapes', silent)
    for shapes, given, words in (
            ('Test Shapes', {}, 'test shapes'), ('Fitted Shapes', {}, 'test shapes'),
            ('Silent Shapes', {}, 'shapes of no stated origin'),
            ('Silent Shapes', {'shapes_of': 'test'}, 'test shapes'),
            # what a set says itself stands over what was chosen
            ('Bar Modes', {'shapes_of': 'test'}, 'model shapes')):
        product = p[mapped(p, made(p, shapes=shapes, **given))]
        assert f'reached by a modal map ({words}) 300 to 900 Hz' in how_mapped(product)
        assert marks_of(product)['predicted']
        assert str(product.comment[0]).startswith(f'{PREDICTED}: reached by a modal map')
        assert 'a prediction and not a measurement' in last(p)['note']


def test_a_tests_shapes_carried_through_a_model_reach_the_component_and_are_a_tests(held):
    p = held
    p.add('Test Geometry', copy.deepcopy(p['Bar']))
    at_gauges = p['Bar Modes']
    for node in sorted({str(dof)[:-2] for dof in at_gauges.coordinate} - {d[:-2] for d in GAUGES}):
        at_gauges = _without(at_gauges, node)
    at_gauges.comment = [''] * at_gauges.num_shapes
    p.add('Test', at_gauges)
    p.link('Test Geometry', 'Test')
    before = ask(p, 'make_component_map', **{**KEPT, 'shapes': 'Test', 'bands': BANDS})
    assert before.kind == 'refused' and 'Expand to Model DOFs' in before.said
    expanded = p.expand_modes('Test', onto='Bar Modes')
    product = p[mapped(p, made(p, shapes=expanded))]
    assert 'reached by a modal map (test shapes)' in how_mapped(product)
    assert off_db(matrix_of(product, 6), response(p['Bar Modes'], CONTROLS)).max() < 0.01


def test_the_check_is_held_where_a_matrix_is_given_and_not_checked_is_said_where_none_is(held):
    p = held
    bare = p[made(p)]
    assert {band['conditions']['left_out_check']['status'] for band in bare.bands} == {'not checked'}
    assert 'not checked by leaving a gauge out' in str(p[mapped(p, 'Modal')].comment[0])
    good = p[made(p, name='Good', check='Field', allowed_db=3.0)]
    for band in good.bands:
        check = band['conditions']['left_out_check']
        assert check['status'] == 'pass' and check['worst_db'] < 0.01
    assert good.read('check')['name'] == 'Field'
    # a pass is at the gauges, and the product says it is no bound at a point with no gauge
    mapped(p, 'Good')
    assert any('does not bound the error' in each for each in last(p)['quality'][0]['notes'])
    # one gauge that moves as no mode does, from 900 Hz up: the bands there fail and are made
    p.add('Local', psd_of(FIELD_F, local(p, '15Z+', 900.0, 1e3), GAUGES))
    name = made(p, name='Local Map', check='Local', allowed_db=3.0)
    checks = [band['conditions']['left_out_check'] for band in p[name].bands]
    assert [each['status'] for each in checks] == ['pass', 'fail', 'fail']
    assert checks[1]['worst_db'] > 3.0
    said = str(p[mapped(p, name)].comment[0])
    assert '300 to 900 Hz passed' in said and '900 to 1800 Hz failed' in said
    assert 'failed' in last(p)['quality'][0]['left_out_check']
    refused = ask(p, 'make_component_map', **{**KEPT, 'bands': BANDS, 'check': 'Field'})
    assert refused.kind == 'refused' and 'there is no default' in refused.said


def test_a_band_that_cannot_be_checked_whole_or_has_no_one_answer_is_made_and_says_so(held):
    p = held
    done(p, 'declare_region', name='Four', channels='\n'.join(FEW[:12]))
    done(p, 'declare_region', name='Two', channels='\n'.join(FEW[:6]))
    # twelve modes for twelve gauges: an answer, and none with a point left out
    band = p[made(p, region='Four', check='Field', allowed_db=3.0)].bands[0]
    assert band['conditions']['left_out_check']['status'] == 'not checked'
    assert any('with a point left out' in each for each in band['conditions']['stretched'])
    asked = {**KEPT, 'region': 'Two', 'bands': '300-900: modal', 'name': 'Short'}
    shown = ask(p, 'make_component_map', **{**asked, 'keep': False})
    assert shown.kind == 'ok' and 'No: 6 gauges for 12 modes' in shown.said
    refused = ask(p, 'make_component_map', **asked)
    assert refused.kind == 'refused' and 'regularized fit by its weight' in refused.said
    band = p[made(p, region='Two', bands='300-900: modal', regularize=1e-3, name='Short')].bands[0]
    assert band['conditions']['regularized'] == 1e-3 and band['conditions']['condition'] is None
    assert not np.iscomplexobj(band['matrix']) and band['matrix'].any()
    assert 'regularized fit of weight 0.001' in band['conditions']['stretched'][0]


def test_modes_the_gauges_see_alike_are_named(held):
    p = held
    twin = copy.deepcopy(p['Bar Modes'])
    at = [list(twin.coordinate).index(each) for each in GAUGES]
    twin.shape_matrix[7, at] = twin.shape_matrix[6, at] + 0.1 * twin.shape_matrix[7, at]
    p.add('Twin', twin)
    (pair,) = p[made(p, shapes='Twin')].bands[0]['conditions']['look_alike']
    assert pair[:2] == pytest.approx([twin.frequency[6], twin.frequency[7]]) and pair[2] > 0.9
    assert p[made(p, name='Apart')].bands[0]['conditions']['look_alike'] == []


def test_the_interfaces_motions_are_the_rigid_body_that_fits_its_points(held):
    p = held
    nodes = (5, 6, 7, 8)
    done(p, 'declare_component', name='Plate', geometry='Bar',
         interface_points='\n'.join(map(str, nodes)))
    name = made(p, component='Plate', give='interface', check='Field', allowed_db=3.0)
    held_map = p[name]
    assert held_map.targets == list(tc.MOTIONS)
    data = p[mapped(p, name)]
    got = data.ordinate.T.reshape(len(data.abscissa), 6, 6)
    # the truth at those points, and the rigid body fitted to it here and not as the package does
    dofs = [f'{n}{a}+' for n in nodes for a in 'XYZ']
    xyz = np.asarray(p['Bar'].node_xyz)[[list(p['Bar'].node_id).index(n) for n in nodes]]
    arm, unit = xyz - xyz.mean(axis=0), np.eye(3)
    rows = np.array([[*unit[a], *(np.cross(unit[k], one)[a] for k in range(3))]
                     for one in arm for a in range(3)])
    inverse = np.linalg.pinv(rows)
    truth = response(p['Bar Modes'], dofs) * G ** 2
    want = inverse @ truth @ inverse.T
    assert off_db(got, want).max() < 0.01
    body = held_map.bands[2]['conditions']['interface']
    lines = FIELD_F >= 1800.0
    left = np.eye(12) - rows @ inverse
    share = np.trace(left @ truth[lines].sum(axis=0) @ left.T) / np.trace(truth[lines].sum(axis=0))
    assert body['rank'] == 6 and body['residual_share'] == pytest.approx(np.real(share), rel=1e-3)
    # two points give fewer motions, and why
    few = p[made(p, give='interface', name='Two Points')]
    assert few.targets == ['X', 'Y', 'Z']
    assert '2 point locations' in few.left_out['RX']


def test_a_point_the_shapes_do_not_have_is_left_out_and_how_to_reach_it_said(held):
    p = held
    short = copy.deepcopy(p['Bar Modes'])
    short.comment = [''] * short.num_shapes
    p.add('Test', _without(short, '23'))
    p['Bar'].length_unit = None
    said = ask(p, 'make_component_map', **{**KEPT, 'shapes': 'Test', 'shapes_of': 'test',
                                           'bands': BANDS})
    assert said.kind == 'ok' and 'Expand to Model DOFs' in said.said
    assert 'has none declared' in said.said
    assert p['Modal'].targets == CONTROLS[:3] and set(p['Modal'].left_out) == set(CONTROLS[3:])
    p.add('Neither', _without(p['Test'], '6'))
    said = ask(p, 'make_component_map', **{**KEPT, 'shapes': 'Neither', 'bands': BANDS})
    assert said.kind == 'refused' and 'no point asked for is in the shapes' in said.said


def _without(shapes, node):
    """The shapes without one node."""
    keep = [k for k, dof in enumerate(shapes.coordinate) if str(dof)[:-2] != node]
    return ShapeSet(frequency=shapes.frequency, damping=shapes.damping,
                    coordinate=[str(shapes.coordinate[k]) for k in keep],
                    shape_matrix=shapes.shape_matrix[:, keep], comment=list(shapes.comment))


def test_a_test_set_with_no_rigid_body_modes_is_told_how_to_add_them_before_it_is_made(held):
    p = held
    elastic = copy.deepcopy(p['Bar Modes'])
    keep = np.flatnonzero(elastic.frequency > 1.0)
    p.add('Elastic', ShapeSet(frequency=elastic.frequency[keep], damping=elastic.damping[keep],
                              coordinate=list(elastic.coordinate),
                              shape_matrix=elastic.shape_matrix[keep], comment=[''] * len(keep)))
    said = ask(p, 'make_component_map', **{**KEPT, 'keep': False, 'shapes': 'Elastic'})
    assert said.kind == 'ok' and 'Generate Rigid Body Modes' in said.said
    band = p[made(p, shapes='Elastic')].bands[0]
    assert any('no rigid-body modes' in each for each in band['conditions']['stretched'])
    band = p[made(p, name='Whole')].bands[0]
    assert not band['conditions']['stretched']


def test_a_map_of_three_routes_is_made_saved_opened_and_applied(held, tmp_path):
    p = held
    name = made(p, geometry='Bar', first_mode=2000.0, basis='As the last test',
                bands='300-900: rigid\n900-1800: modal\n1800-3000: stated 0.01 g^2/Hz')
    p.save(tmp_path / 'p.hforge')
    back = Project.open(tmp_path / 'p.hforge')
    assert back[name] == p[name] and back[name].sha256 == p[name].sha256
    product = back[mapped(back, name)]
    assert how_mapped(product) == (
        'reached by a rigid-body map 300 to 900 Hz, reached by a modal map (model shapes) 900 to '
        '1800 Hz, reached by a stated level 1800 to 3000 Hz')
    got, f = matrix_of(product, 6), product.abscissa
    np.testing.assert_allclose(got[f >= 1800], np.tile(0.01 * np.eye(6), (sum(f >= 1800), 1, 1)),
                               atol=1e-15)
    middle = (f >= 900) & (f < 1800)
    want = response(p['Bar Modes'], CONTROLS)
    assert off_db(got[middle], want[middle]).max() < 0.01
    # the rigid band is its own, and not the modal one carried down
    assert off_db(got[f < 900], want[f < 900]).max() > 0.5
    routes = last(back)['quality'][0]['route_of_each_band']
    assert [each['route'] for each in routes.values()] == ['rigid', 'modal', 'stated']


@pytest.mark.parametrize('bands, said', [
    ('modal', 'needs its upper end'), ('60-: modal', 'needs its upper end'),
    ('300-900: modal 3', 'is not a band and its route')])
def test_a_modal_band_is_typed_with_both_ends_and_no_more(held, bands, said):
    answer = ask(held, 'make_component_map', **{**KEPT, 'bands': bands})
    assert answer.kind == 'refused' and said in answer.said, answer.said
