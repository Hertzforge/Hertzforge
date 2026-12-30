"""What the data and the map were taken with, at what level, over what band, and whether anything was
measured at the component: each a look with its sentence, and none of them a stop. Every matrix here is
simulated, and the numbers are worked by hand."""

from __future__ import annotations

import copy

import pytest

from hertzforge.core.component import Component
from hertzforge.core.component_configuration import stood_of
from hertzforge.core.component_map import ComponentMap
from hertzforge.core.specify_findings import KINDS, severity_of

from .specify_states import RECORD, ask, done
from .test_specify_component_map import matrix
from .test_specify_derive_component import (  # noqa: F401  (a fixture)
    OWN,
    derive,
    still_open,
    system,
)
from .test_specify_map_check import bar, bends, checked, feet  # noqa: F401  (two fixtures)
from .test_specify_mimo import F, G, found, last, psd_of

DIFFERS, LOADS = 'component_differs', 'component_loads_mount'
LEVEL, OUTSIDE, UNCHECKED = 'map_level_differs', 'outside_lab_band', 'map_not_at_component'


def of(p, kind):
    return [each for each in found(last(p)) if each.kind == kind]


def mapped(p, name='Two', source='Table'):
    done(p, 'map_to_component', source=source, map=name, **RECORD)


def stood(p, source, what, event='Cruise', **more):
    done(p, 'state_stood', component='Box', environment='Life', event=event, source=source,
         stood=what, **more)


@pytest.fixture
def tested(system):  # noqa: F811
    """A system with a field record and a lab test of its map, and a component's environment."""
    done(system, 'check_component_map', map='Map', against='Bench', allowed_db=30.0)
    return system


def looks(p, kind, event='Cruise'):
    derive(p)
    return [each for each in still_open(p, event) if each.kind == kind]


def held(p, kind):
    """The findings of a kind in the steps of the component's derivations, as they were made."""
    return [each for name, record in p.items() if type(record).__name__ == 'DerivationRecord'
            and record.environment == OWN for step in record.steps for entry in step['quality']
            for each in entry.get('findings', ()) if each['kind'] == kind]


# ---- what stood in the component's place --------------------------------------------------------


def test_what_nobody_stated_is_said_as_not_stated_and_never_as_the_same(tested):
    (one, *_more) = looks(tested, DIFFERS)
    assert one.severity == 'look' and one.accepts
    first = held(tested, DIFFERS)[0]
    assert 'is not stated, and neither is it for' in first['details']['sheet']
    assert first['details']['known_difference'] is False
    # one side stated is still not both
    stood(tested, 'Run 2', 'component')
    looks(tested, DIFFERS)
    said = [each['details']['sheet'] for each in held(tested, DIFFERS)]
    assert any('is not stated, so whether it is what stood there in the field records is not known' in each
               for each in said)


def test_what_nobody_stated_of_a_map_is_one_finding_however_many_records_it_is_applied_to(tested):
    """The mode shapes of a model have nothing stated; each flight that is mapped has."""
    for name in ('Table', 'Run 2'):
        stood(tested, name, 'component')
    looks(tested, DIFFERS)
    # the other event's record has nothing stated, and is told apart
    each = [one['details'] for one in held(tested, DIFFERS) if 'neither is it' not in one['details']['sheet']]
    assert len(each) == 2 and each[0]['sheet'] == each[1]['sheet'] and each[0]['facts'] == each[1]['facts']
    assert len([one for one in still_open(tested, 'Cruise') if one.kind == DIFFERS]) == 1


def test_the_same_in_both_is_no_finding_and_two_that_differ_are_a_known_difference(tested):
    stood(tested, 'Run 2', 'component')
    stood(tested, 'Bench', 'component')
    looks(tested, DIFFERS)
    assert not [each for each in held(tested, DIFFERS)
                if each['details']['facts']['field_with'] == ['component']]
    stood(tested, 'Bench', 'mass_simulator')
    looks(tested, DIFFERS)
    (one,) = [each for each in held(tested, DIFFERS)
              if each['details']['facts']['field_with'] == ['component']]
    assert one['details']['known_difference'] is True
    assert one['details']['sheet'].startswith('Known difference. ')
    assert 'was a mass simulator, and in Run 2 it was the component itself' in one['details']['sheet']


def test_records_reduced_in_one_step_each_keep_what_stood_in_their_own(system):  # noqa: F811
    system.add('Raw 2', copy.deepcopy(system['Raw']))
    done(system, 'add_environment_source', environment='Life', event='Cruise', source='Raw 2',
         source_class='field')
    stood(system, 'Raw', 'component')
    stood(system, 'Raw 2', 'nothing')
    done(system, 'start_derivation', environment='Life', event='Cruise', name='Reduced')
    done(system, 'reduce_data', derivation='Reduced', source='Raw', more='Raw 2', spectrum='matrix',
         frame_s=0.25)
    made = [each['name'] for each in system['Reduced'].steps[-1]['produced']]
    assert [stood_of(system, system['Box'], [each]) for each in made] == [['component'], ['nothing']]


def test_a_map_of_the_gauges_alone_that_nothing_checked_rests_on_nothing_of_the_components(system):  # noqa: F811
    looks(system, DIFFERS)
    assert not held(system, DIFFERS)


@pytest.mark.parametrize('what, mass, own, raised', [
    ('component', None, 2.0, None), ('same_design', None, 2.0, None),
    ('nothing', None, 2.0, 'nothing in the place of Box'),
    ('mass_simulator', None, 2.0, 'its mass is not stated'),
    ('mass_simulator', 3.0, 2.0, 'its mass was 3 kg, against 2 kg of the component'),
    ('mass_simulator', 3.0, None, 'whose mass is not known'),
    ('mass_simulator', 2.1, 2.0, None)])
def test_data_taken_without_the_component_says_what_was_there(system, what, mass, own, raised):  # noqa: F811
    system['Box'].mass_kg = own
    stood(system, 'Run 2', what, **({} if mass is None else {'stand_in_mass': mass}))
    opened = looks(system, LOADS)
    assert len(opened) == (raised is not None)
    if raised:
        (one,) = held(system, LOADS)
        assert raised in one['details']['sheet'] and one['details']['known_difference'] is True


def test_the_mass_of_a_stand_in_is_kept_with_it_and_read_back(system):  # noqa: F811
    stood(system, 'Run 2', 'mass_simulator', stand_in_mass=3.0)
    again = Component.from_dict(system['Box'].as_dict())
    assert [each['mass_kg'] for each in again.stood] == [3.0]
    said = ask(system, 'state_stood', component='Box', environment='Life', event='Cruise',
               source='Run 2', stood='mass_simulator', stand_in_mass=-1.0)
    assert said.kind == 'refused' and 'above 0' in said.said


# ---- what a lab test showed of the map ----------------------------------------------------------


def test_a_map_nothing_checked_at_the_component_says_so_until_a_test_does(feet):  # noqa: F811
    mapped(feet)
    (one,) = of(feet, UNCHECKED)
    assert 'No lab test checked the map at the component, 20 to 200 Hz' in one.details['sheet']
    assert not of(feet, OUTSIDE)
    checked(feet, against=bends(feet, 2.0))
    mapped(feet)
    assert not of(feet, UNCHECKED) and not of(feet, OUTSIDE)


def test_a_band_past_the_lab_tests_own_is_named(feet):  # noqa: F811
    """A lab test of 20 to 100 Hz, and the map used to 200 Hz."""
    s, dofs = matrix(feet, 'Table')
    feet.add('Narrow', psd_of(F[F <= 100.0], s[F <= 100.0] / G ** 2, dofs))
    checked(feet, against='Narrow')
    mapped(feet)
    (one,) = of(feet, OUTSIDE)
    assert one.bands == ((100.0, 200.0),) and not of(feet, UNCHECKED)
    assert 'it was checked at the component 20 to 100 Hz' in one.details['sheet']


def test_a_tests_shapes_cover_the_band_of_their_modes():
    conditions = {'shapes_from': 'test', 'shapes_hz': [50.0, 200.0], 'left_out_check': {'status': 'pass'}}
    band = {'low': 20.0, 'high': 500.0, 'route': 'modal', 'matrix': [[1.0]], 'conditions': conditions}

    def bands(change):
        made = ComponentMap('points', ['1Z+'], ['2Z+'], [{**band, 'conditions': {**conditions, **change}}])
        return [each.bands for each in made.findings('Map', 20.0, 500.0) if each.kind == OUTSIDE]
    # a tenth past its first and last mode, this project's own
    ((below, above),) = bands({})
    assert below == pytest.approx((20.0, 50.0 / 1.1)) and above == pytest.approx((220.0, 500.0))
    assert not bands({'shapes_from': 'model'}) and not bands({'shapes_hz': [0.0, 480.0]})


def test_a_lab_test_run_at_another_level_is_a_known_difference_with_the_size_of_it(feet):  # noqa: F811
    lab = bends(feet, 1.0, 'Loud')
    # ten times the density is 10 dB
    feet[lab].ordinate = 10.0 * feet[lab].ordinate
    checked(feet, against=lab, records='Table')
    mapped(feet)
    (one,) = of(feet, LEVEL)
    assert one.measured == pytest.approx(10.0, abs=1e-6) and one.limit == 6.0
    assert one.details['known_difference'] and 'Loud was run 10 dB over Table' in one.details['sheet']
    feet[lab].ordinate = 0.2 * feet[lab].ordinate           # 3 dB over
    checked(feet, against=lab, records='Table')
    mapped(feet)
    assert not of(feet, LEVEL)


def test_none_of_them_stops_the_work_or_waits_for_a_person():
    for kind in (DIFFERS, LOADS, LEVEL, OUTSIDE, UNCHECKED):
        assert severity_of(kind, KINDS[kind][3]) == 'look' and KINDS[kind][3] is False
