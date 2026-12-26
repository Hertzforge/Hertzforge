"""RMS Stress and Compare Stress in the window: offered on what is picked in the tree and nothing
else, drawn as the form opens with nothing added, the band dragged on the density's plot, added on
Apply, and drawn from the tree afterward, on the model only when it is picked too."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import numpy as np
import pytest

from hertzforge.core.data import Psd
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError

from .test_element_shapes_op import _row, _run, _stage

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_element_shapes import _cells
from test_element_stress import _forces

STRESS, COMPARE = 'project.compute_element_stress', 'project.compare_element_stresses'
SET = 'Bar Modes Strain/Stress'
LINES = np.arange(80.0, 151.0, 2.0)


@pytest.fixture
def state():
    made = projects.new({'title': 'p'})
    project = made.project
    project.add('Bar', _cells())
    project.solve_modes('Bar', num_modes=12)
    project['Bar Modes'].frequency[6:] = 100.0 + 6.0 * np.arange(6)
    project['Bar Modes'].damping[:] = 0.05
    project.element_shapes('Bar Modes')
    project.add('Forces', _forces(LINES)[0])
    return made


def _rows(views):
    return {row['label']: row for view in views if view['view'] == 'reading'
            for row in view['rows']}


def _pair(state):
    """A stress and one of twice it, both added as Apply adds them."""
    project = state.project
    test = _rows(_run(state, STRESS, {'source': SET, 'response': 'Forces', 'keep': True})
                 )['Added']['value']
    half = copy.deepcopy(project[test])
    half.rms = half.rms / 2.0
    return test, project.add('Field', half)


def test_the_form_draws_before_anything_is_added_and_apply_adds(state):
    row = _row(state, ['Bar', SET, 'Forces'], STRESS)
    assert row['ready'] and row['fill'] == {'source': SET, 'response': 'Forces'}
    before = list(state.project)
    views = _run(state, STRESS, row['fill'])
    assert list(state.project) == before
    assert [view['view'] for view in views] == ['shape3d', 'spectrum', 'reading']
    rows = _rows(views)
    assert 'Added' not in rows and rows['Band']['value'] == '79 to 151 Hz'
    added = _rows(_run(state, STRESS, {**row['fill'], 'keep': True}))['Added']['value']
    held = state.project[added]
    np.testing.assert_allclose(_stage({'views': views})['element_map']['values'], held.rms,
                               rtol=1e-6)
    assert rows['Highest RMS']['value'] == pytest.approx(held.rms.max())
    assert rows['At element']['value'] == str(held.element[held.rms.argmax()])
    assert rows['RMS over the volume']['value'] == pytest.approx(
        np.sqrt((held.volume * held.rms ** 2).sum() / held.volume.sum()))


def test_the_band_is_dragged_on_the_densitys_plot(state):
    fill = {'source': SET, 'response': 'Forces'}
    plot = _run(state, STRESS, fill)[1]
    # the three forces' own densities, and none of the terms between them
    assert len(plot['series']) == 3
    [region] = plot['regions']
    assert (region['x0'], region['x1']) == (79.0, 151.0) and region['kind'] == 'span'
    drag = region['drag']
    assert drag['op'] == STRESS
    moved = _run(state, STRESS, {**fill, drag['low']: 100.0, drag['high']: 120.0})
    assert (moved[1]['regions'][0]['x0'], moved[1]['regions'][0]['x1']) == (100.0, 120.0)
    assert _stage({'views': moved})['element_map']['label'].endswith('100 to 120 Hz')
    # one end left at 0 is the density's own
    assert _rows(_run(state, STRESS, {**fill, 'low': 100.0}))['Band']['value'] == '100 to 151 Hz'
    with pytest.raises(ProtocolError, match='no line from 200 to 300 Hz'):
        _run(state, STRESS, {**fill, 'low': 200.0, 'high': 300.0})


def test_a_density_that_moves_nothing_it_can_read_is_not_offered(state):
    project = state.project
    project.add('Moved', Psd(LINES, np.ones((1, len(LINES))), response_dof=['1Z+'],
                             reference_dof=['1Z+'], ordinate_dim='acceleration**2/frequency'))
    row = _row(state, ['Bar', SET, 'Moved'], STRESS)
    assert not row['ready'] and row['reason'] == 'It needs a CPSD of forces or modal displacements'


def _table(state, *objects):
    return projects.actions(state, {'objects': list(objects), 'records': {}, 'part': None})['table']


def test_rms_stress_waits_for_the_model_it_is_drawn_on(state):
    row = _row(state, [SET, 'Forces'], STRESS)
    assert not row['ready'] and row['reason'] == 'It needs Bar picked too'
    assert 'geometry' in _table(state, SET, 'Forces')['more']
    assert 'psd' in _table(state, 'Bar', SET)['more']
    state.project.add('Plate', _cells(along=4))
    row = _row(state, ['Plate', SET, 'Forces'], STRESS)
    assert not row['ready'] and row['reason'] == f'{SET} goes with Bar, not Plate'


def test_rms_stress_waits_for_the_geometry_its_forces_are_placed_by(state):
    """Forces on a test's geometry act where that geometry has them, so it is read as the model
    is. A density of modal displacements is at no place, whatever it is linked with."""
    project = state.project
    project.add('Test Geometry', _cells())
    project.link('Test Geometry', 'Forces')
    row = _row(state, ['Bar', SET, 'Forces'], STRESS)
    assert not row['ready'] and row['reason'] == 'It needs Test Geometry picked too'
    row = _row(state, ['Bar', 'Test Geometry', SET, 'Forces'], STRESS)
    assert row['ready'] and row['fill'] == {'source': SET, 'response': 'Forces'}
    [stage] = [view for view in _run(state, STRESS, row['fill']) if view['view'] == 'shape3d']
    assert stage['title'].endswith('on Bar')
    ones = np.ones((1, len(LINES)))
    project.add('Modal', Psd(LINES, ones, response_dof=['mode 7'], reference_dof=['mode 7'],
                             ordinate_dim='length**2/frequency'))
    project.link('Test Geometry', 'Modal')
    from hertzforge.service import selection

    assert [one.name for one in selection.reads(project, STRESS, {'source': SET,
                                                                  'response': 'Modal'})] == ['Bar']


def test_a_comparison_needs_no_model_and_is_mapped_on_the_one_picked(state):
    test, field = _pair(state)
    project = state.project
    row = _row(state, [test, field], COMPARE)
    assert row['ready'] and row['fill'] == {'test': test, 'field': field, 'geometry': ''}
    assert 'geometry' in row['omit'], 'the form lists no geometry that is not picked'
    assert 'geometry' in _table(state, test, field)['more']
    assert [view['view'] for view in _run(state, COMPARE, row['fill'])] == ['scatter', 'reading']
    project.link('Bar', field)
    project.add('Plate', _cells(along=4))
    row = _row(state, ['Bar', test, field], COMPARE)
    assert row['ready'] and row['fill']['geometry'] == 'Bar'
    said = f'{test} goes with Bar, not Plate'
    row = _row(state, ['Plate', test, field], COMPARE)
    assert not row['ready'] and row['reason'] == said
    # a script is told the same
    with pytest.raises(ProtocolError, match=said):
        _run(state, COMPARE, {'test': test, 'field': field, 'geometry': 'Plate'})


def test_a_comparison_is_the_first_picked_over_the_second(state):
    test, field = _pair(state)
    row = _row(state, [test, 'Bar', field], COMPARE)
    assert row['fill'] == {'test': test, 'field': field, 'geometry': 'Bar'}
    views = _run(state, COMPARE, row['fill'])
    held = _stage({'views': views})['element_map']
    np.testing.assert_allclose(held['values'], 20 * np.log10(2.0), rtol=1e-5)
    rows = _rows(views)
    for label in ('RMS error', 'Mean'):
        assert rows[label]['value'] == pytest.approx(6.0206, abs=1e-3)
    assert rows['Within ±3 dB']['value'] == 0.0
    assert 'Furthest above' in rows and 'Furthest below' not in rows
    other = _row(state, [field, test], COMPARE)['fill']
    assert other['test'] == field
    assert _rows(_run(state, COMPARE, other))['Mean']['value'] == pytest.approx(-6.0206, abs=1e-3)
    wide = _rows(_run(state, COMPARE, {**row['fill'], 'tolerance': 7.0, 'keep': True}))
    assert wide['Within ±7 dB']['value'] == pytest.approx(100.0)
    assert state.project[wide['Added']['value']].tolerance_db == 7.0
    with pytest.raises(ProtocolError, match='above 0 dB'):
        _run(state, COMPARE, {**row['fill'], 'tolerance': 0.0})


def test_the_scatter_is_the_test_against_the_field_a_point_an_element(state):
    test, field = _pair(state)
    project = state.project
    project[field].element = project[field].element + 1000
    views = _run(state, COMPARE, {'test': test, 'field': field, 'geometry': 'Bar',
                                  'tolerance': 6.0, 'keep': True})
    assert [view['view'] for view in views] == ['shape3d', 'scatter', 'reading']
    drawn = views[1]
    np.testing.assert_array_equal(drawn['y_values'], project[test].rms)
    np.testing.assert_allclose(drawn['x_values'], project[test].rms / 2.0)
    assert (drawn['y']['label'], drawn['x']['label']) == ('Test RMS stress', 'Field RMS stress')
    # the point is named by the test's element, as the map's is
    assert drawn['point'] == 'Element'
    np.testing.assert_array_equal(drawn['ids'], project[test].element)
    np.testing.assert_allclose(drawn['reads']['values'], 20 * np.log10(2.0), rtol=1e-5)
    equal, sides = drawn['lines']
    assert equal == {'label': 'Test equals field', 'factors': [1.0], 'dashed': False}
    assert sides['label'] == '±6 dB' and sides['dashed']
    np.testing.assert_allclose(20 * np.log10(sides['factors']), [-6.0, 6.0])
    assert drawn['x']['scale'] == drawn['y']['scale'] == 'log'
    # the comparison kept is drawn the same way when it is picked
    kept = _rows(views)['Added']['value']
    shown = projects.show(state, {'objects': [kept], 'records': {}, 'part': None})['views']
    assert [view['view'] for view in shown] == ['scatter', 'reading']
    np.testing.assert_array_equal(shown[0]['y_values'], drawn['y_values'])
    assert shown[0]['lines'] == drawn['lines']


def test_the_scatter_opens_linear_when_no_element_has_both_stresses(state):
    test, field = _pair(state)
    held = state.project[field]
    held.rms = np.where(np.arange(len(held.rms)) == 0, held.rms, 0.0)
    drawn = _run(state, COMPARE, {'test': test, 'field': field})[0]
    assert drawn['x']['scale'] == drawn['y']['scale'] == 'log'
    # every element is sent, those a log axis has no place for as well
    assert len(drawn['x_values']) == len(held.rms) and (drawn['x_values'] == 0).sum() > 0
    held.rms = np.zeros(len(held.rms))
    drawn = _run(state, COMPARE, {'test': test, 'field': field})[0]
    assert drawn['x']['scale'] == drawn['y']['scale'] == 'linear'


def test_the_scatter_is_in_the_display_units_on_both_axes(state):
    from hertzforge.service import display_units

    test, field = _pair(state)
    plain = _run(state, COMPARE, {'test': test, 'field': field})[0]
    moved = _run(state, COMPARE, {'test': test, 'field': field})[0]
    display_units.convert([moved], 'in-slinch-lbf-s (g)')
    for axis in ('x', 'y'):
        assert moved[axis]['unit'] == 'psi'
        np.testing.assert_allclose(moved[f'{axis}_values'], plain[f'{axis}_values'] / 6894.757293,
                                   rtol=1e-6)
    np.testing.assert_array_equal(moved['reads']['values'], plain['reads']['values'])
    assert moved['lines'] == plain['lines']


def test_a_scatter_holds_one_quantity_and_a_value_of_each_kind_a_point():
    from hertzforge.service import views as v

    pa, psi = v.axis('a', 'Pa', 'log'), v.axis('b', 'psi', 'log')
    say = {'point': 'Element', 'ids': [1, 2], 'reads': ('c', 'dB', [0.0, 0.0])}
    with pytest.raises(ValueError, match='one quantity on one scale'):
        v.scatter('s', pa, psi, [1.0, 2.0], [1.0, 2.0], **say)
    with pytest.raises(ValueError, match='one quantity on one scale'):
        v.scatter('s', pa, v.axis('b', 'Pa', 'linear'), [1.0, 2.0], [1.0, 2.0], **say)
    with pytest.raises(ValueError, match='every point has'):
        v.scatter('s', pa, pa, [1.0, 2.0], [1.0], **say)


def test_a_test_read_on_another_model_is_drawn_on_the_fields(state):
    """A stress from another project, linked with nothing here or with a model that lacks the
    component: the comparison is mapped on the field's model, its elements found by place."""
    test, field = _pair(state)
    project = state.project
    theirs = copy.deepcopy(project[test])
    theirs.element = theirs.element[::-1].copy()
    project.add('Theirs', theirs)
    project.link('Bar', field)
    want = _stage({'views': _run(state, COMPARE, {'test': test, 'field': field,
                                                  'geometry': 'Bar'})})['element_map']
    # linked with nothing, it is drawn on the one geometry picked with it
    assert _stage(projects.show(state, {'objects': ['Bar', 'Theirs']}))['title'].endswith('on Bar')
    plate = _cells()
    plate.node_xyz = np.asarray(plate.node_xyz) + 5.0
    project.add('Plate', plate)
    with pytest.raises(ProtocolError, match='Theirs cannot be drawn: on Plate, no element is '
                                            'where element'):
        projects.show(state, {'objects': ['Plate', 'Theirs']})
    project.link('Plate', 'Theirs')
    assert _row(state, ['Bar', 'Theirs', field], COMPARE)['ready']
    views = _run(state, COMPARE, {'test': 'Theirs', 'field': field, 'geometry': 'Bar',
                                  'keep': True})
    np.testing.assert_array_equal(_stage({'views': views})['element_map']['owner'], want['owner'])
    # the one kept is linked with the test's model, and is still mapped on the field's
    kept = _rows(views)['Added']['value']
    shown = projects.show(state, {'objects': [kept, 'Bar']})
    assert _stage(shown)['title'].endswith('on Bar')


def test_scores_that_are_not_finite_are_said_in_words(state):
    test, field = _pair(state)
    project = state.project
    project[test].rms[0] = 0.0
    rows = _rows(_run(state, COMPARE, {'test': test, 'field': field}))
    assert rows['RMS error']['value'].startswith('not finite: the test has no stress')
    project[field].rms[:] = 0.0
    rows = _rows(_run(state, COMPARE, {'test': test, 'field': field}))
    assert rows['Result']['value'].startswith('No element was judged') and 'Mean' not in rows


def _kinds(state, *objects):
    return [view['view'] for view in projects.show(state, {'objects': list(objects)})['views']]


def test_each_is_mapped_on_its_model_when_that_is_picked_with_it(state):
    test, field = _pair(state)
    project = state.project
    ratio = project.compare_element_stresses(test, field)
    for name, alone, act in ((test, ['table', 'reading'], 'show.table'),
                             (ratio, ['scatter', 'reading'], 'show.plot')):
        assert _kinds(state, name) == alone
        assert _row(state, [name], act) and not _row(state, [name], 'show.map')
        assert 'geometry' in _table(state, name)['more']
        # what a comparison draws alone is kept beside its map
        assert _kinds(state, 'Bar', name) == ['shape3d', *(k for k in alone if k != 'table')]
        shown = projects.show(state, {'objects': [name, 'Bar']})
        assert _stage(shown)['element_map']['elements'] == 14
        assert _row(state, ['Bar', name], 'show.map')
    # each on the one geometry picked for both
    assert _kinds(state, 'Bar', test, ratio) == ['shape3d', 'reading',
                                                 'shape3d', 'scatter', 'reading']
    kinds = {entry['name']: entry['kind'] for entry in projects.summary(state)['objects']}
    assert kinds[test] == 'element_stress' and kinds[ratio] == 'stress_comparison'


def test_on_another_geometry_nothing_is_mapped_and_the_note_names_its_own(state):
    test, field = _pair(state)
    project = state.project
    project.link('Bar', field)
    ratio = project.compare_element_stresses(test, field)
    project.add('Plate', _cells(along=4))
    for name in (test, ratio):
        shown = projects.show(state, {'objects': ['Plate', name]})
        assert not any('element_map' in view for view in shown['views'])
        assert f'{name} goes with Bar, not Plate' in shown['note']
        assert not _row(state, ['Plate', name], 'show.map')
        assert 'geometry' in _table(state, 'Plate', name)['more']


def test_a_stress_alone_lists_its_highest_elements_in_the_display_units(state, monkeypatch):
    from hertzforge.service import display_units, ops_element_stress

    test, _field = _pair(state)
    held = state.project[test]
    [table, _reading] = projects.show(state, {'objects': [test]})['views']
    assert len(table['rows']) == len(held.rms) == 14
    order = np.argsort(-held.rms, kind='stable')
    assert [int(row[0]) for row in table['rows']] == held.element[order].tolist()
    np.testing.assert_allclose([float(row[1]) for row in table['rows']], held.rms[order], rtol=1e-5)
    np.testing.assert_allclose([[float(x) for x in row[2:]] for row in table['rows']],
                               held.xyz[order], rtol=1e-5, atol=1e-9)
    display_units.convert([table], 'in-slinch-lbf-s (g)')
    assert table['columns'][1] == 'RMS von Mises stress [psi]'
    assert float(table['rows'][0][1]) == pytest.approx(held.rms.max() / 6894.757293, rel=1e-3)
    monkeypatch.setattr(ops_element_stress, 'LISTED', 3)
    [table, _reading] = projects.show(state, {'objects': [test]})['views']
    assert len(table['rows']) == 3 and table['title'].endswith('the 3 highest of 14 elements')
