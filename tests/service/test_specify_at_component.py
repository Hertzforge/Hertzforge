"""What a specification is written at, once the records are at the component: the motions of its
interface in table coordinates, the controls on it, and the points whose response is held or watched.
Every matrix here is simulated."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge import Psd
from hertzforge.core import reference_matrix as rm
from hertzforge.core.data import HARDWARE, SIM
from hertzforge.core.environment import how_mapped
from hertzforge.core.limit_prediction import _record_at
from hertzforge.core.modal_response import modal_response_density
from hertzforge.core.transform import matrix_at

from .specify_states import RECORD, ask, done, state
from .test_specify_component_map import KEPT
from .test_specify_mimo import FIELD_F, FORCES, GAUGES, SAME, F, G, last, psd_of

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


# ---- a structure whose component's motion is known ----------------------------------------------

EVENTS = {'Climb': (60.0, 5, 3.0), 'Cruise': (600.0, 5, 1.0)}
RESPONSES = [f'{node}{axis}+' for node in (6, 23) for axis in 'XYZ']


def flights(seed=7, frames=64, gain_error=0.02):
    """A simulated bending bar in two events of five flights each: forces of levels that differ from
    flight to flight, estimated over so many frames, and gauges each off by a gain of their own.
    (the project with its records at the gauges, {record: the true matrix at the component})."""
    p, _names = state('field')
    shapes, rng = p['Bar Modes'], np.random.default_rng(seed)
    gauge, there = matrix_at(shapes, GAUGES).values, matrix_at(shapes, RESPONSES).values
    done(p, 'new_environment', name='Service')
    truth, n = {}, len(FORCES)
    for event, (seconds, many, level) in EVENTS.items():
        done(p, 'add_environment_event', environment='Service', event=event, kind='random',
             duration_s=seconds, occurrences=10)
        for k in range(many):
            size = np.sqrt(level) * 10.0 ** (rng.normal(0.0, 2.0, n) / 20.0)
            x = rng.normal(size=(frames, n, FIELD_F.size, 2)) @ [1.0, 1.0j] / np.sqrt(2.0)
            forces = np.einsum('tif,tjf->ijf', np.conj(x), x) / frames * np.outer(size, size)[
                :, :, None]
            force = Psd(FIELD_F, forces.reshape(n * n, -1),
                        response_dof=[a for a in FORCES for _b in FORCES],
                        reference_dof=[b for _a in FORCES for b in FORCES],
                        ordinate_dim='force**2/frequency')
            m = shapes.num_shapes
            modal = np.asarray(modal_response_density(force, shapes).ordinate).T.reshape(-1, m, m)
            gains = 1.0 + gain_error * rng.normal(size=len(GAUGES))
            name = f'{event} {k + 1}'
            truth[name] = there @ modal @ there.T / G ** 2
            p.add(name, psd_of(FIELD_F, (gains[:, None] * gauge) @ modal @ (gains[:, None] * gauge).T
                               / G ** 2, GAUGES, SIM, dof=2.0 * frames))
            done(p, 'add_environment_source', environment='Service', event=event, source=name,
                 source_class='field')
    done(p, 'declare_component', name='Box', geometry='Bar', interface_points='1\n4',
         response_points='6\n23')
    done(p, 'declare_region', name='Gauges', channels='\n'.join(GAUGES))
    done(p, 'make_component_map', component='Box', region='Gauges', shapes='Bar Modes', nearest=10,
         keep=True, give='response_points', name='To Box',
         bands='300-900: modal\n900-1800: modal\n1800-3000: modal')
    done(p, 'derive_for_component', environment='Service', map='To Box', name='Box Service',
         keep=True)
    return p, truth


@pytest.fixture(scope='module')
def flown():
    return flights()


def of_event(p, event):
    """(the derivation of an event of the component's environment, its mapped sources by name)."""
    name = next(each for each in p if type(p[each]).__name__ == 'DerivationRecord'
                and p[each].environment == 'Box Service' and p[each].event == event)
    return name, [each['object'] for each in p['Box Service'].event(event)['sources']]


def limit_at(p, event, **given):
    name, sources = of_event(p, event)
    done(p, 'derive_limit_rebuild', source=sources[0], more='\n'.join(sources[1:]),
         derivation=name, **given)
    return p[p[name].steps[-1]['produced'][0]['name']]


def true_limit(truth, event, **settings):
    """The same limit taken from the true motions, with no map between."""
    records = [rm.RecordMatrix(FIELD_F, matrix, tuple(RESPONSES), 64.0, 1.0, 'g', name, SIM)
               for name, matrix in truth.items() if name.startswith(event)]
    return rm.derive_limit_rebuild(records, **settings)


def test_the_limit_at_the_component_is_the_one_its_true_motions_give(flown):
    """The simulated truth case: two events, ten records, gauges off by 2 % each."""
    p, truth = copy.deepcopy(flown)
    for event in EVENTS:
        ours = limit_at(p, event)
        want = true_limit(truth, event, statistic='tolerance', coverage=0.95, confidence=0.5)
        got = np.array([np.real(at(ours, dof[:-1])) for dof in RESPONSES]).T / G ** 2
        lines = np.isin(FIELD_F, ours.abscissa)
        apart = 10.0 * np.log10(got / want.autospectra[lines])
        # the levels of the rebuild at each point, line by line
        assert np.sqrt(np.mean(apart ** 2)) < 0.5 and np.abs(apart).max() < 3.0


def test_a_ceiling_and_a_watched_level_are_the_limit_of_the_records_at_the_point(flown):
    p, truth = copy.deepcopy(flown)
    name, sources = of_event(p, 'Climb')
    whole = limit_at(p, 'Climb')
    asked = {'source': sources[0], 'more': '\n'.join(sources[1:]), 'limited': '6Y+',
             'watched': '23Z+', 'derivation': name}
    answer = ask(p, 'response_limits', **asked)
    assert answer.kind == 'ok', answer.said
    step = p[name].steps[-1]
    made = p[step['produced'][0]['name']]
    assert list(made.response_dof) == ['6Y+', '23Z+'] and made.source == SIM
    for k, dof in enumerate(('6Y', '23Z')):
        np.testing.assert_allclose(np.real(made.ordinate[k]), np.real(at(whole, dof)), rtol=1e-9)
    want = true_limit(truth, 'Climb', statistic='tolerance', coverage=0.95, confidence=0.5)
    k = RESPONSES.index('6Y+')
    assert np.abs(10 * np.log10(np.real(made.ordinate[0]) / G ** 2 / want.autospectra[
        np.isin(FIELD_F, made.abscissa), k])).max() < 3.0
    # marked as the system's data through the map, and as nothing a test module holds
    assert how_mapped(made).startswith('reached by')
    said = next(each['response_limits'] for each in step['quality'] if 'response_limits' in each)
    assert (said['6Y+']['held'], said['23Z+']['held']) == ('Ceiling', 'Watched')
    assert "the system's records, reached by" in said['6Y+']['whose']
    assert 'reported after the run' in answer.said and 'reported after the run' in step['note']
    # and a limit channel of the report's test requirement finds its level there by the point
    assert [_record_at(made, dof, 'acceleration') for dof in ('6Y+', '23Z+')] == [0, 1]


def test_response_limits_refuse_only_what_has_no_number(flown):
    p, _truth = copy.deepcopy(flown)
    name, sources = of_event(p, 'Climb')
    for given, words in (({}, 'name the points'), ({'limited': '9Z+'}, 'do not have 9Z+'),
                         ({'limited': '6Y+', 'watched': '6Y+'}, 'named twice')):
        said = ask(p, 'response_limits', source=sources[0], more='\n'.join(sources[1:]),
                   derivation=name, **given)
        assert said.kind == 'refused' and words in said.said


@pytest.mark.parametrize('operation, given', [
    ('derive_reference_matrix', {'exponent': 7.0, 'service_seconds': 600.0, 'test_seconds': 60.0,
                                 'margin_db': 0.0}),
    ('derive_limit_rebuild', {})])
def test_the_response_points_feed_a_several_shaker_reference_unchanged(flown, operation, given):
    """The controls of the test are on the component: its records in, its reference out, with the
    cross terms by the policies there are."""
    p, truth = copy.deepcopy(flown)
    name, sources = of_event(p, 'Climb')
    asked = dict(source=sources[0], more='\n'.join(sources[1:]), derivation=name, **given)
    answer = ask(p, operation, **asked)
    assert answer.kind == 'ok', answer.said
    made = p[p[name].steps[-1]['produced'][0]['name']]
    assert list(dict.fromkeys(made.response_dof)) == RESPONSES
    # held, its coherence and phase are those of the true motions' average
    average = np.mean([matrix for each, matrix in truth.items() if each.startswith('Climb')], axis=0)
    lines = np.isin(FIELD_F, made.abscissa)
    a, b = (np.real(at(made, dof)) for dof in ('6Y', '23Y'))
    k, m = RESPONSES.index('6Y+'), RESPONSES.index('23Y+')
    ours = at(made, '6Y', '23Y') / np.sqrt(a * b)
    true = (average[:, k, m] / np.sqrt(np.real(average[:, k, k] * average[:, m, m])))[lines]
    kept = np.abs(ours) > 0
    assert kept.mean() > 0.5 and np.abs(ours - true)[kept].max() < 0.1
    # and dropped where the policy keeps none
    asked['coherence_floor'] = 0.99
    done(p, operation, **asked)
    bare = p[p[name].steps[-1]['produced'][0]['name']]
    assert (np.abs(at(bare, '6Y', '23Y')) > 0).mean() < kept.mean()
    np.testing.assert_allclose(np.real(at(bare, '6Y')), a, rtol=0.2)


def test_the_forms_open_on_the_mapped_records(flown):
    """The unchanged operations are offered what the event has, though a map made it."""
    p, _truth = copy.deepcopy(flown)
    name, sources = of_event(p, 'Climb')
    before = len(p[name].steps)
    assert ask(p, 'derive_limit_rebuild', derivation=name, combine_events='Climb').kind == 'ok'
    step = p[name].steps[-1]
    assert len(p[name].steps) == before + 1
    assert {read['name'] for read in step['reads']} == set(sources)
