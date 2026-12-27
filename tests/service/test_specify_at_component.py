"""What a specification is written at, once the records are at the component: the motions of its
interface in table coordinates.
Every matrix here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import HARDWARE

from .specify_states import RECORD, ask, done, state
from .test_specify_component_map import KEPT
from .test_specify_mimo import GAUGES, SAME, F, G, last, psd_of

MOTIONS = ['X', 'Y', 'Z', 'RX', 'RY', 'RZ']


@pytest.fixture
def six():
    """The six motions of a rigid fixture's interface, `Motions`, from the matrix `Table`."""
    p, _names = state('map')
    done(p, 'make_component_map', give='interface', bands='rigid', name='Six', **KEPT)
    (made,) = done(p, 'map_to_component', source='Table', map='Six', **RECORD)
    p.rename(made, 'Motions')
    return p


@pytest.fixture
def bar_at_feet():
    """A bending bar, three points of it reached from the gauges by its modes: nine channels."""
    p, _names = state('field')
    done(p, 'declare_component', name='Box', geometry='Bar', interface_points='6\n23\n28')
    done(p, 'declare_region', name='Face', channels='\n'.join(GAUGES))
    done(p, 'make_component_map', component='Box', region='Face', shapes='Bar Modes', nearest=10,
         keep=True, give='interface_points', name='Modal', bands='300-3000: modal')
    (name,) = done(p, 'map_to_component', source='Field', map='Modal', **RECORD)
    return p, name


def reading(answer, label):
    return next(row['value'] for view in answer.views if view['view'] == 'reading'
                for row in view['rows'] if row['label'] == label)


def table(p, source='Motions', **given):
    done(p, 'derive_table_reference', source=source, **{
        'states': '6dof', **SAME, **given}, **RECORD)
    return p[last(p)['produced'][0]['name']]


def dofs(reference):
    return [each.removesuffix('+') for each in dict.fromkeys(reference.response_dof)]


def at(reference, a, b=None):
    """One term of a reference, as it holds it."""
    rows = [(x.removesuffix('+'), y.removesuffix('+')) for x, y in zip(
        reference.response_dof, reference.reference_dof, strict=True)]
    return np.asarray(reference.ordinate)[rows.index((a, b or a))]


def test_six_motions_give_the_reference_the_sensors_give_rotations_and_all(six):
    """The rigid fit of the same sensors about the same point is the truth of it."""
    point = ', '.join(repr(float(x)) for x in six['Six'].reference_point)
    ours = table(six)
    plain = table(six, 'Table', geometry='Fixture', reference_point=point)
    assert dofs(ours) == dofs(plain) == MOTIONS
    np.testing.assert_allclose(ours.ordinate, plain.ordinate, rtol=1e-6,
                               atol=1e-8 * np.abs(plain.ordinate).max())
    assert np.abs(at(ours, 'X', 'RY')).max() > 0, 'the cross terms with the rotations are there'


def test_each_motion_is_specified_limited_or_free(six):
    whole = table(six)
    ours = table(six, state_rx='limited', state_ry='free', ceilings='')
    assert dofs(ours) == ['X', 'Y', 'Z', 'RZ']
    np.testing.assert_allclose(at(ours, 'RZ'), at(whole, 'RZ'), rtol=1e-9)
    entry = next(each for each in last(six)['quality'] if 'limited' in each)
    assert entry['limited'] == ['RX'] and entry['ceilings']['RX']['rms'] > 0
    in_rad = table(six, rotations='rad/s**2')
    np.testing.assert_allclose(at(in_rad, 'RZ'), at(whole, 'RZ'), rtol=1e-9)


def test_a_modal_maps_points_go_through_the_rigid_fit_with_the_share_that_is_rigid(bar_at_feet):
    p, name = bar_at_feet
    answer = ask(p, 'derive_table_reference', source=name, geometry='Bar', states='6dof', **SAME,
                 **RECORD)
    assert answer.kind == 'ok', answer.said
    said = reading(answer, 'Rigid misfit at the gauges')
    assert 'times the limit' in said and 'Over the limit' in said, 'the bar bends in this band'
    (shown,) = [view for view in answer.views if 'motion the rigid fit explains' in view['title']]
    assert len(shown['series' if 'series' in shown else 'drawables']) == 9


def test_no_misfit_is_shown_of_motions_nobody_fitted_here(six):
    answer = ask(six, 'derive_table_reference', source='Motions', states='6dof', **SAME, **RECORD)
    assert 'no gauge is fitted' in answer.said and 'Add a sensor to check it' not in answer.said
    assert not {each['kind'] for entry in last(six)['quality'] for each in entry.get('findings', ())
                } & {'gauge_unchecked', 'motions_poorly_resolved', 'motions_unresolved'}
    motions = next(view for view in answer.views if view['title'] == 'Motions')
    # a column with nothing in it is not shown
    assert 'Rests on Unchecked' not in motions['columns'] and len(motions['rows']) == 6
    read = {each.get('param') for each in last(six)['reads']}
    assert 'geometry' not in read


@pytest.mark.parametrize('held', [['X', 'Y', 'Z'], ['Z']])
def test_three_motions_or_one_are_taken_and_the_others_are_free(six, held):
    matrix = np.array([[at(six['Motions'], a, b) for b in held] for a in held])
    six.add('Some', psd_of(F, np.moveaxis(matrix, 2, 0) / G ** 2, [f'{m}+' for m in held], HARDWARE))
    six['Life'].add_source(six['Record'].event, 'Some', six['Some'], 'field')
    said = ask(six, 'derive_table_reference', source='Some', states='6dof', **SAME, **RECORD)
    assert said.kind == 'refused' and 'type the reference point' in said.said
    ours = table(six, 'Some', reference_point='0, 0, 0')
    assert dofs(ours) == held
    np.testing.assert_allclose(at(ours, 'Z'), at(table(six), 'Z'), rtol=1e-9)
    said = ask(six, 'derive_table_reference', source='Some', states='6dof', state_rx='specified',
               reference_point='0, 0, 0', **SAME, **RECORD)
    assert said.kind == 'refused' and 'does not hold RX' in said.said


def test_another_point_than_the_maps_is_refused_with_what_to_do(six):
    said = ask(six, 'derive_table_reference', source='Motions', states='6dof',
               reference_point='1, 0, 0', **SAME, **RECORD)
    assert said.kind == 'refused' and 'make a map about the other point' in said.said


def test_sensors_still_need_their_geometry(six):
    said = ask(six, 'derive_table_reference', source='Table', states='6dof', **SAME, **RECORD)
    assert said.kind == 'refused' and 'name the geometry' in said.said


def test_the_reference_matrix_says_which_operation_takes_the_rotations(six):
    said = ask(six, 'derive_reference_matrix', source='Motions', coherence_confidence=0.0, **SAME,
               **RECORD)
    assert said.kind == 'ok'
    assert 'Reference in Table Coordinates takes a point\'s rotations' in said.said


def test_the_folder_of_it_says_the_motions_were_given(six, tmp_path):
    (made,) = done(six, 'derive_table_reference', source='Motions', states='6dof', **SAME, **RECORD)
    done(six, 'write_reference_folder', specification=made, folder=str(tmp_path / 'out'), **RECORD)
    words = ''.join(path.read_text(errors='ignore') for path in (tmp_path / 'out').iterdir()
                    if path.suffix == '.json')
    assert 'as they were given, and no fit to sensors' in words
