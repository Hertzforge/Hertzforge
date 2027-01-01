"""A shock, a replication and random with tones taken from a system's environment to a component's, and
the routes that read them there. Every record here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import HARDWARE, SIM

from .specify_states import ask, done
from .test_specify_frf_map import MADE, held  # noqa: F401 (a fixture)
from .test_specify_map_history import EVENT, bar, moved, pushes, record  # noqa: F401 (a fixture)
from .test_specify_mimo import CONTROLS, FORCES, GAUGES, found, matrix_of  # noqa: F401

OWN = 'Box in Service'
SHOCKS = {'per_octave': '6', 'low': 300.0, 'high': 1600.0}


@pytest.fixture
def service(bar):  # noqa: F811
    """A system with a shock and a random event with tones, each with records at the gauges."""
    for k, seed in enumerate((7, 8, 9), 1):
        bar.add(f'Shock {k}', record(moved(bar, GAUGES, pushes(seed=seed)), GAUGES, HARDWARE))
    done(bar, 'new_environment', name='Service')
    for event, kind, names in (('Release', 'shock', ('Shock 1', 'Shock 2', 'Shock 3')),
                               ('Transport', 'replication', ('Shock 1',)),
                               ('Cruise', 'random_and_tones', ('Flight', 'Shock 2'))):
        done(bar, 'add_environment_event', environment='Service', event=event, kind=kind,
             duration_s=2.0, occurrences=6)
        for name in names:
            done(bar, 'add_environment_source', environment='Service', event=event, source=name,
                 source_class='field')
    return bar


def derive(p, **given):
    said = ask(p, 'derive_for_component', **{'environment': 'Service', 'map': 'Fine', 'keep': True, **given})
    assert said.kind == 'ok', said.said
    return said


def sources(p, event):
    return p[OWN].event(event)['sources']


def derivation(p, event):
    return next(name for name, each in p.items() if type(each).__name__ == 'DerivationRecord'
                and each.environment == OWN and each.event == event)


def rows(said, title='Records'):
    (view,) = [each for each in said.views if each.get('title') == title]
    return [dict(zip(view['columns'], row, strict=True)) for row in view['rows']]


def test_a_shocks_records_are_mapped_as_histories_and_the_event_keeps_its_kind(service):
    shown = {(each['Event'], each['Record']): each for each in rows(derive(service, keep=False))}
    assert shown['Release', 'Shock 1']['What Is Done'] == 'Map' and OWN not in service
    derive(service)
    event = service[OWN].event('Release')
    assert (event['kind'], event['occurrences']) == ('shock', 6)
    assert [type(service[each['object']]).__name__ for each in event['sources']] == ['TimeHistory'] * 3
    for each in event['sources']:
        assert each['class'] == 'model' and 'measured map' in each['mapped']['reached']
        assert each['mapped']['matrix'] == each['mapped']['record'], 'read from the record itself'
        assert service[each['object']].shocks == (EVENT,)
    assert [each['mapped']['record'] for each in sources(service, 'Transport')] == ['Shock 1']
    # brought up to date with nothing changed, nothing is done
    again = {each['What Is Done'] for each in rows(derive(service))}
    assert again == {'As it is'}


def test_random_with_tones_takes_both_the_matrix_and_the_history(service):
    done(service, 'start_derivation', environment='Service', event='Cruise', name='System')
    derive(service)
    kinds = {each['mapped']['record']: type(service[each['object']]).__name__
             for each in sources(service, 'Cruise')}
    assert kinds == {'Flight': 'Psd', 'Shock 2': 'TimeHistory'}


def test_a_record_with_a_history_and_a_matrix_is_two_sources_of_random_with_tones(service):
    """The floor is a density and the tones are read against time."""
    from hertzforge.core.component_environment import came_to

    done(service, 'start_derivation', environment='Service', event='Cruise', name='System')
    done(service, 'reduce_data', source='Shock 2', derivation='System', spectrum='matrix', frame_s=0.1)
    event = service['Service'].event('Cruise')
    both = [name for name, _missing in came_to(service, 'Service', event, 'Shock 2', GAUGES)]
    assert [type(service[each]).__name__ for each in both] == ['Psd', 'TimeHistory']
    one = [name for name, _missing in came_to(service, 'Service', {**event, 'kind': 'random'},
                                              'Shock 2', GAUGES)]
    assert one == both[:1]
    for kind in ('shock', 'sine', 'replication'):
        got = came_to(service, 'Service', {**event, 'kind': kind}, 'Shock 2', GAUGES)
        assert [name for name, _missing in got] == both[1:], 'a waveform is read from the record'
    derive(service)
    got = [each for each in sources(service, 'Cruise') if each['mapped']['record'] == 'Shock 2']
    assert sorted(type(service[each['object']]).__name__ for each in got) == ['Psd', 'TimeHistory']
    assert {each['What Is Done'] for each in rows(derive(service))} == {'As it is'}


def test_a_shock_measured_again_is_mapped_again_in_its_place(service):
    derive(service)
    before = [each['object'] for each in sources(service, 'Release')]
    was = np.array(service[before[1]].ordinate)
    service['Shock 2'].ordinate = np.asarray(service['Shock 2'].ordinate) * 2.0
    assert {each['Record']: each['What Is Done'] for each in rows(derive(service))
            if each['Event'] == 'Release'} == {
        'Shock 1': 'As it is', 'Shock 2': 'Map again', 'Shock 3': 'As it is'}
    assert [each['object'] for each in sources(service, 'Release')] == before
    np.testing.assert_allclose(service[before[1]].ordinate, 2.0 * was, atol=1e-9 * np.abs(was).max())


def test_the_shock_route_limits_and_shapes_the_mapped_shocks(service):
    """From the system's records to a shock specification at the component, by the operations any shock
    goes through, beside the same made of the true motion there."""
    derive(service)
    name = derivation(service, 'Release')
    source, *more = [each['object'] for each in sources(service, 'Release')]
    asked = {'source': source, 'more': '\n'.join(more), **SHOCKS, 'derivation': name}
    (limit,) = done(service, 'limit_shocks', **asked)
    (shape,) = done(service, 'shape_shock', limit=limit, tolerance='MIL-STD-810H', dof='6Z+',
                    derivation=name)
    assert type(service[shape]).__name__ == 'ShockSpecification'
    # the true motion at the component through the same step
    for k, seed in enumerate((7, 8, 9), 1):
        service.add(f'True {k}', record(moved(service, CONTROLS, pushes(seed=seed)), CONTROLS, HARDWARE))
    (true,) = done(service, 'limit_shocks', source='True 1', more='True 2\nTrue 3', **SHOCKS)
    got, want = service[limit], service[true]
    f = np.asarray(got.abscissa)
    np.testing.assert_allclose(f, want.abscissa)
    inside = f > 400.0
    off = 20.0 * np.log10(np.abs(got.ordinate[0][inside]) / np.abs(want.ordinate[0][inside]))
    print('simulated: limit error in dB', np.abs(off).max())
    assert inside.sum() > 8 and np.abs(off).max() < 0.05


def test_the_lines_of_a_shock_response_past_the_mapped_band_are_named(service):
    done(service, 'make_component_map', **{**MADE, 'frfs': 'Fine FRFs', 'name': 'Split',
                                           'geometry': 'Bar',
                                           'bands': '350-1000: measured\n1000-3000: zone'})
    derive(service, map='Split')
    name, source = derivation(service, 'Release'), sources(service, 'Release')[0]['object']
    done(service, 'reduce_shocks', source=source, **SHOCKS, derivation=name)
    (past,) = [each for each in found(service[name].steps[-1])
               if each.kind == 'lines_outside_mapped_band']
    (low, high) = past.bands
    assert (low[1], high[0]) == (350.0, 1000.0) and low[0] < 350.0 and high[1] > 1400.0
    assert past.record_name == source and '1000 to' in past.details['sheet']
    stops = [each for step in service[name].steps for each in found(step)
             if each.kind == 'history_stops_below_band']
    assert {each.measured for each in stops} == {1000.0}


def test_a_shock_through_a_map_of_another_level_is_a_look_and_a_rigid_one_is_not(service):
    derive(service)
    step = next(each for each in service[derivation(service, 'Release')].steps
                if each['operation'] == 'project.map_to_component')
    (level,) = [each for each in found(step) if each.kind == 'map_level_not_the_shocks']
    assert level.severity == 'look' and not level.person_only
    assert 'a lab run, Fine FRFs' in level.details['sheet'] and level.record_name == 'Shock 1'
    # a run that says it is simulated is called so
    service['Fine FRFs'].source = SIM
    done(service, 'make_component_map', **{**MADE, 'frfs': 'Fine FRFs', 'name': 'Of Simulated',
                                           'bands': 'measured'})
    done(service, 'start_derivation', environment='Service', event='Release', name='Again')
    done(service, 'map_to_component', source='Shock 1', map='Of Simulated', derivation='Again')
    (level,) = [each for each in found(service['Again'].steps[-1])
                if each.kind == 'map_level_not_the_shocks']
    assert 'a simulated lab run, Fine FRFs' in level.details['sheet']
    # random with tones is no shock, though its record has a marked window
    done(service, 'make_component_map', **{**MADE, 'name': 'Body', 'geometry': 'Bar', 'bands': 'rigid'})
    done(service, 'start_derivation', environment='Service', event='Release', name='By Hand')
    done(service, 'map_to_component', source='Shock 1', map='Body', derivation='By Hand')
    assert 'map_level_not_the_shocks' not in {
        each.kind for each in found(service['By Hand'].steps[-1])}


def test_a_pyroshock_through_a_map_is_a_look_however_it_was_marked(service):
    derive(service)
    name = derivation(service, 'Release')
    kinds = {each.kind for step in service[name].steps for each in found(step)}
    assert 'map_on_pyroshock' not in kinds
    source = sources(service, 'Release')[0]['object']
    done(service, 'reduce_shocks', source=source, pyroshock=True, **SHOCKS, derivation=name)
    (near,) = [each for each in found(service[name].steps[-1]) if each.kind == 'map_on_pyroshock']
    assert near.severity == 'look' and 'pyroshock' in near.details['sheet']
    # and where Screen Data was told so of the record, before it is mapped
    done(service, 'start_derivation', environment='Service', event='Release', name='Screens')
    (seen,) = done(service, 'screen_data', source='Shock 2', signal='pyroshock', derivation='Screens')
    done(service, 'map_to_component', source=seen, map='Fine', derivation='Screens')
    assert 'map_on_pyroshock' in {each.kind for each in found(service['Screens'].steps[-1])}
