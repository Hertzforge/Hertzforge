"""A map to a component as it is made and applied: the routes shown first, what a mapped matrix says
of itself, and what the steps after it read."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge import TimeHistory
from hertzforge.core import table_coordinates as tc
from hertzforge.core.brought_in import confirm, mark
from hertzforge.core.canonical import choice
from hertzforge.core.environment import PREDICTED, how_mapped, marks_of
from hertzforge.core.wording import NOT_WHERE_NO_GAUGE, RIGID_MISFIT
from hertzforge.service import action_table, show
from hertzforge.service.protocol import ProtocolError

from .specify_states import RECORD, ask, done, state
from .test_specify_mimo import (
    CORNERS,
    FIT,
    GAUGES,
    MAPPED,
    SAME,
    TWELVE,
    F,
    G,
    found,
    last,
    rigid,
    run,
)

MADE = {'component': 'Box', 'region': 'Face', 'geometry': 'Fixture'}
KEPT = {**MADE, 'keep': True}


def offered(p, name):
    """The verbs a tree offers for one object of a project."""
    return [each['verb'] for each in action_table.action_table(p, [name], {})['rows'] if each['ready']]


def test_a_map_is_offered_its_tables_and_an_import_to_confirm_only_while_one_waits():
    """A map draws tables and no curves of its own, and only what an agent brought in waits."""
    p, _names = state('map')
    done(p, 'make_component_map', give='interface_points', name='Judged', basis='Judged',
         bands='stated 0.01 g^2/Hz', **KEPT)
    for name in ('Map', 'Judged', 'Life'):
        assert 'Confirm Import' not in offered(p, name)
    assert offered(p, 'Judged')[0] == 'Table' and 'Plot' not in offered(p, 'Judged')
    assert 'table' in {each['view'] for each in show.show(p, ['Judged'], {}, None)['views']}
    mark(p['Judged'], choice('agent', 'preparer'), 'Survey.hforge')
    assert 'Confirm Import' in offered(p, 'Judged')
    confirm(p['Judged'], 'A. Person')
    assert 'Confirm Import' not in offered(p, 'Judged')


def matrix(p, name):
    """An object's matrix in SI, and its channels."""
    data = p[name]
    dofs = list(dict.fromkeys(data.response_dof))
    n = len(dofs)
    return np.asarray(data.ordinate).T.reshape(-1, n, n), dofs


def mapped(p, **given):
    (added,) = done(p, 'map_to_component', source='Table', **{'map': 'Map', **RECORD, **given})
    return added


def table_said(p, **given):
    return ask(p, 'make_component_map', **{**MADE, 'give': 'interface', **given})


def test_the_fourth_foot_of_a_rigid_fixture_is_reached_from_the_other_three():
    p, _names = state('map')
    got, dofs = matrix(p, mapped(p))
    want, held = matrix(p, 'Table')
    at = [held.index(each) for each in dofs]
    assert set(dofs) == set(TWELVE)
    np.testing.assert_allclose(got, want[:, at][:, :, at], rtol=1e-8,
                               atol=1e-9 * np.abs(want).max())


def test_the_interface_motions_are_about_the_components_own_point_in_si():
    p, _names = state('map')
    (name,) = done(p, 'make_component_map', give='interface', bands='rigid', name='Six', **KEPT)
    got, dofs = matrix(p, mapped(p, map=name))
    assert dofs == [f'{each}+' for each in tc.MOTIONS] and p[name].reference_point == pytest.approx(
        list(CORNERS.mean(axis=0)))
    want, held = matrix(p, 'Table')
    # every gauge of the fixture read from the six motions again, with the arithmetic written out
    unit = np.eye(3)
    arm = CORNERS - CORNERS.mean(axis=0)
    a = np.array([[*unit['XYZ'.index(d[1])], *(np.cross(unit[k], arm[int(d[0]) - 1])[
        'XYZ'.index(d[1])] for k in range(3))] for d in held])
    np.testing.assert_allclose(a @ got @ a.T, want, rtol=1e-7, atol=1e-8 * np.abs(want).max())
    data = p[last(p)['produced'][0]['name']]
    assert data.known_dim(0) == 'acceleration**2/frequency'
    assert data.known_dim(data.num_records - 1) == 'angular_acceleration**2/frequency'


def test_with_no_band_typed_the_routes_are_shown_and_nothing_is_made():
    p, _names = state('map')
    before = list(p)
    said = table_said(p)
    assert said.kind == 'ok' and list(p) == before
    assert 'Not judged: the first elastic mode is not known' in said.said
    assert 'Up to 100 Hz, 0.50' in table_said(p, first_mode=200.0).said
    done(p, 'declare_region', name='Two', channels='1X+\n1Y+\n1Z+\n2X+\n2Y+\n2Z+')
    few = table_said(p, region='Two')
    assert few.kind == 'ok' and 'three gauges not in a line' in few.said
    assert 'it has 2 gauge locations' in few.said
    none = table_said(p, geometry='')
    assert none.kind == 'ok' and 'No: name the geometry' in none.said
    refused = table_said(p, keep=True)
    assert refused.kind == 'refused' and 'which route reaches each band' in refused.said


def test_a_map_past_the_band_suggested_is_made_and_says_how_far():
    p, _names = state('map')
    (name,) = done(p, 'make_component_map', give='interface', bands='20-60: rigid',
                   first_mode=100.0, name='Far', **KEPT)
    assert 'used here up to 60 Hz: 1.20 times that' in table_said(
        p, bands='20-60: rigid', first_mode=100.0).said
    said = ask(p, 'map_to_component', source='Table', map=name, **RECORD)
    assert said.kind == 'ok' and '1.20 times that' in said.said
    assert '65 to 200 Hz is in no band of the map' in said.said


def test_a_stated_band_gives_its_level_and_never_reads_as_measured():
    p, _names = state('map')
    done(p, 'make_component_map', give='interface_points', name='Part', basis='As the last test',
         bands='20-60: direct\n60-200: stated 0.01 g^2/Hz', **KEPT)
    held = p['Part']
    assert held.targets == TWELVE[:9] and held.left_out['4X+'].startswith('20 to 60 Hz')
    name = mapped(p, map='Part')
    got, dofs = matrix(p, name)
    want, all_dofs = matrix(p, 'Table')
    at = [all_dofs.index(each) for each in dofs]
    f = p[name].abscissa
    own = want[:, at][:, :, at][np.isin(p['Table'].abscissa, f)]
    np.testing.assert_allclose(got[f < 60], own[f < 60], rtol=1e-12)
    np.testing.assert_allclose(got[f >= 60], np.tile(0.01 * G ** 2 * np.eye(9), (sum(f >= 60), 1, 1)))
    assert marks_of(p[name])['predicted']
    assert how_mapped(p[name]) == 'reached by a stated level 60 to 200 Hz'
    routes = last(p)['quality'][0]['route_of_each_band']
    assert routes['60 to 200 Hz']['basis'] == 'As the last test'
    # nor may it be named a measured source of an event
    done(p, 'add_environment_event', environment='Life', event='Climb', kind='random',
         duration_s=60.0)
    said = ask(p, 'add_environment_source', environment='Life', event='Climb', source=name,
               source_class='field')
    assert said.kind == 'refused' and 'reached by a stated level' in said.said


def test_a_direct_map_gives_the_gauges_own_rows_and_carries_no_mark():
    p, _names = state('map')
    done(p, 'make_component_map', give='interface_points', name='Own', bands='direct', **KEPT)
    name = mapped(p, map='Own')
    assert not marks_of(p[name])['predicted'] and how_mapped(p[name]) == ''
    got, dofs = matrix(p, name)
    want, held = matrix(p, 'Table')
    at = [held.index(each) for each in dofs]
    np.testing.assert_allclose(got, want[:, at][:, :, at], rtol=1e-14)


def test_a_mapped_matrix_goes_into_table_coordinates_and_the_reference_keeps_the_mark():
    p, _names = state('map')
    name = mapped(p)
    (made,) = done(p, 'derive_table_reference', states='6dof', **{**FIT, 'source': name}, **RECORD)
    assert str(p[made].comment[0]).startswith(f'{PREDICTED}: reached by a rigid-body map')
    found = {each['kind']: each['effect'] for entry in last(p)['quality']
             for each in entry.get('findings', ())}
    assert 'reached by a rigid-body map' in found['rests_on_mapping']
    assert 'averages_inherited' in found
    # what the same fixture gives with no map before it, since the fixture is rigid
    (plain,) = done(p, 'derive_table_reference', states='6dof', **FIT, **RECORD)
    np.testing.assert_allclose(p[made].ordinate, p[plain].ordinate, rtol=1e-6,
                               atol=1e-7 * np.abs(p[plain].ordinate).max())


def test_the_misfit_of_what_a_rigid_map_made_is_not_shown_as_a_check():
    """Such a map gives a rigid body's motion however far the structure bends."""
    p, _names = state('map')
    row = {}
    for source in (mapped(p), 'Table'):
        answer = ask(p, 'derive_table_reference', states='6dof', **{**FIT, 'source': source},
                     **RECORD)
        (row[source],) = [each for view in answer.views if view['view'] == 'reading'
                          for each in view['rows'] if each['label'] == RIGID_MISFIT]
        assert last(p)['quality'][0]['rigid']['words'] == row[source]['value']
    ours, plain = row.values()
    assert ours['value'].startswith('Not a check here: a rigid-body map made the motion of 20 to')
    assert ours['status'] == 'warn' and NOT_WHERE_NO_GAUGE.removesuffix('.') in ours['value']
    assert plain['value'].startswith('Within the limit') and plain['status'] == 'pass'


def test_a_misfit_beside_a_rigid_band_is_kept_and_says_where_it_is_silent():
    p, _names = state('map')
    p.add('Bent', rigid(bent='3Z+')[0])
    done(p, 'declare_region', name='All', channels='\n'.join(TWELVE))
    done(p, 'make_component_map', give='interface_points', name='Part',
         bands='20-60: rigid\n60-200: direct', **{**KEPT, 'region': 'All'})
    (name,) = done(p, 'map_to_component', source='Bent', map='Part', **RECORD)
    answer = ask(p, 'derive_table_reference', states='6dof', **{**FIT, 'source': name}, **RECORD)
    (row,) = [each for view in answer.views if view['view'] == 'reading'
              for each in view['rows'] if each['label'] == RIGID_MISFIT]
    assert row['value'].startswith('Over the limit') and row['status'] == 'fail'
    assert 'says nothing of the lines where a rigid-body map made the motion of 20 to 60 Hz' \
        in row['value']


def test_a_reference_mapped_after_it_is_offered_the_map_the_project_has():
    """Map Field to Control Points finds it too, and offers this map only where there is one."""
    p, _names = state('field')
    (kept,) = done(p, 'derive_reference_matrix', source='Field', coherence_confidence=0.0, **SAME,
                   **RECORD)

    def offered(op, **given):
        done(p, op, source=kept, **given, **RECORD)
        (one,) = [each for each in found(last(p)) if each.kind == 'derived_before_mapping']
        return one.default_action, one.actions

    through = {key: value for key, value in MAPPED.items() if key != 'source'}
    assert offered('expand_field', **through) == ('map_first', ('accept_by_name',))
    done(p, 'declare_component', name='Box', geometry='Bar', interface_points='1\n4')
    done(p, 'declare_region', name='Face', channels='\n'.join(GAUGES))
    done(p, 'make_component_map', component='Box', region='Face', give='interface_points',
         bands='direct', name='Map', keep=True)
    both = ('map_first', ('map_to_component_first', 'accept_by_name'))
    assert offered('expand_field', **through) == both
    assert offered('map_to_component', map='Map') == both


def test_the_step_names_the_map_and_says_when_what_it_was_made_from_changed():
    p, _names = state('map')
    mapped(p)
    read = {each['name']: each for each in last(p)['reads']}
    assert read['Map']['param'] == 'map' and read['Map']['class'] == 'model'
    assert not [each for each in last(p)['quality'][0]['notes'] if 'has changed' in each]
    p['Face'].notes = 'Checked'
    said = ask(p, 'map_to_component', source='Table', map='Map', **RECORD)
    assert 'Face has changed since Map was made from it' in said.said


def test_a_history_beside_a_matrix_and_a_matrix_without_a_gauge_are_refused_in_words():
    p, _names = state('map')
    p.add('Run', TimeHistory(np.arange(8) / 8.0, np.zeros((1, 8)), response_dof=['1X+'],
                             ordinate_dim='acceleration'))
    said = ask(p, 'map_to_component', source='Table', more='Run', map='Map', **RECORD)
    assert said.kind == 'refused' and 'are mapped in a step each' in said.said
    short = copy.deepcopy(p['Table'])
    short.delete_records([k for k, pair in enumerate(
        zip(short.response_dof, short.reference_dof, strict=True)) if '2Y+' in pair])
    p.add('Short', short)
    said = ask(p, 'map_to_component', source='Short', map='Map', **RECORD)
    assert said.kind == 'refused' and 'does not have 2Y+' in said.said


def test_an_agent_makes_a_rigid_map_and_may_not_state_a_level():
    p, _names = state('map')
    run(p, 'project.make_component_map', 'helper', **KEPT, give='interface', bands='rigid',
        first_mode=200.0, name='Agents')
    held = p['Agents']
    assert held.bands[0]['chosen']['by'] == 'agent' and held.elastic.source == 'model'
    for given in ({'bands': '20-60: stated 0.01 g^2/Hz'}, {'bands': 'rigid', 'basis': 'Judged'}):
        with pytest.raises(ProtocolError, match='a person\'s judgement') as refusal:
            run(p, 'project.make_component_map', 'helper', **KEPT, give='interface', **given)
        assert refusal.value.reason == 'person_only'


def test_a_stated_level_an_agent_imported_is_not_used_until_a_person_confirms_it():
    p, _names = state('map')
    done(p, 'make_component_map', give='interface_points', name='Stated', basis='Judged',
         bands='stated 0.01 g^2/Hz', **KEPT)
    for name in ('Stated', 'Map'):
        mark(p[name], choice('agent', 'helper'), 'brought.hforge')
    asked = {'source': 'Table', 'map': 'Stated', **RECORD}
    assert ask(p, 'map_to_component', **asked).kind == 'refused'
    # a map no person stated a level in waits for nobody
    assert ask(p, 'map_to_component', **{**asked, 'map': 'Map'}).kind == 'ok'
    confirm(p['Stated'], 'A. Person')
    assert ask(p, 'map_to_component', **asked).kind == 'ok'


@pytest.mark.parametrize('bands, basis, said', [
    ('20-60 rigid', '', 'is not a band and its route'),
    ('60-20: rigid', '', 'from a lower frequency'),
    ('20-60: rigid 3', '', 'is not a band and its route'),
    ('20-60: elastic', '', 'is not a band and its route'),
    ('stated 0.01', 'Judged', 'needs its unit'),
    ('stated 0.01 g^2/Hz', '', 'its basis in words'),
    ('stated 0.01 N', 'Judged', 'not a unit of it'),
    ('stated 2 x 9X+', 'Judged', '9X+ is not a gauge of Face'),
])
def test_a_band_that_cannot_be_read_one_way_is_refused(bands, basis, said):
    p, _names = state('map')
    answer = table_said(p, bands=bands, basis=basis, give='interface_points')
    assert answer.kind == 'refused' and said in answer.said, answer.said


def test_a_span_no_band_takes_is_a_row_of_the_map_and_is_said_of_what_it_made():
    p, _names = state('map')
    said = table_said(p, bands='20-60: rigid\n100-200: nearest', give='interface_points', name='Apart', keep=True)
    rows = next(each['rows'] for each in said.views if each.get('title') == 'Bands')
    assert [row[:2] for row in rows] == [
        ['20 to 60 Hz', 'Rigid body'], ['60 to 100 Hz', 'None'], ['100 to 200 Hz', 'Nearest gauge']]
    made = mapped(p, map='Apart')
    assert not ((p[made].abscissa > 60.0) & (p[made].abscissa < 100.0)).any()
    (gap,) = [each for each in found(last(p)) if each.kind == 'band_with_no_route']
    assert gap.severity == 'look' and gap.bands == ((60.0, 100.0),)
    assert 'no route in 60 to 100 Hz. The level there is drawn between the bands beside it' in \
        gap.details['sheet']
    # nothing is drawn across it where a source ends in it, and two bands that meet leave none
    assert 'band_with_no_route' not in {each.kind for each in p['Apart'].findings('Apart', 20.0, 80.0)}
    assert not p['Map'].gaps()


def test_a_level_typed_in_another_unit_is_the_same_level():
    p, _names = state('map')
    for name, level in (('A', '0.01 g^2/Hz'), ('B', f'{0.01 * G ** 2!r} (m/s^2)^2/Hz'),
                        ('C', '2 x 1X+')):
        done(p, 'make_component_map', give='interface_points', name=name, basis='Judged',
             bands=f'stated {level}', **KEPT)
    first, second, third = (np.real(matrix(p, mapped(p, map=name))[0][:, 0, 0]) for name in 'ABC')
    np.testing.assert_allclose(first, second, rtol=1e-12)
    want, dofs = matrix(p, 'Table')
    np.testing.assert_allclose(third, 2.0 * np.real(want[:, dofs.index('1X+'), dofs.index('1X+')]))
    assert third.size == F.size
