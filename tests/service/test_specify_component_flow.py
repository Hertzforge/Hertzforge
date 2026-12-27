"""Run All Stages in the environment of a component and along one axis of it: it runs through on what
was mapped, with every look left open, and stops only where a person chooses. All data simulated."""

from __future__ import annotations

from .specify_states import ask, done
from .test_specify_axis_histories import along as along_z
from .test_specify_axis_histories import single as single_z
from .test_specify_component_map import SAME
from .test_specify_derive_component import derivation, derive, still_open, system  # noqa: F401
from .test_specify_frf_map import held  # noqa: F401
from .test_specify_map_history import bar  # noqa: F401
from .test_specify_map_shock import derive as derive_shocks
from .test_specify_map_shock import service  # noqa: F401
from .test_specify_single_axis import _flown, flown, single, taken  # noqa: F401
from .test_specify_single_axis import derivation as of_axis
from .test_specify_single_axis import still_open as open_on_axis


def run(p, name, **given):
    said = ask(p, 'run_all_stages', **{'derivation': name, 'keep': True, **given})
    assert said.kind == 'ok' and 'refused' not in said.said, said.said
    return said.said


def ran(p, name):
    return [step['operation'].partition('.')[2] for step in p[name].steps]


def test_an_axis_runs_to_its_margin_with_the_looks_left_open(flown):  # noqa: F811
    single(flown)
    for axis in 'XYZ':
        name = of_axis(flown, axis)
        before = {each.kind for each in open_on_axis(flown, axis) if each.severity == 'look'}
        said = run(flown, name)
        assert 'no rule chooses a margin' in said
        assert ran(flown, name)[-2:] == ['combine_sources', 'shape_profile']
        after = {each.kind for each in open_on_axis(flown, axis) if each.severity == 'look'}
        assert before and before <= after


def test_a_ceiling_on_the_response_is_not_taken_for_the_level_of_the_test(flown):  # noqa: F811
    """Response Limits is at Combine and makes a specification: the limit of the axis is still to be made."""
    single(flown)
    name = of_axis(flown, 'Z')
    point = {'source': 'Table', 'statistic': 'envelope', 'derivation': name}
    (ceiling,) = done(flown, 'response_limits', limited='4Z+', **point)
    said = run(flown, name)
    assert 'no rule chooses a margin' in said
    assert ran(flown, name)[-3:] == ['response_limits', 'combine_sources', 'shape_profile']
    shaped = flown[name].steps[-1]['params']['limit']
    assert shaped != ceiling and shaped == flown[name].steps[-2]['produced'][0]['name']
    # and one made after the profile sends nobody back to Combine
    done(flown, 'response_limits', limited='3Z+', **point)
    assert 'Nothing more could be run' in run(flown, name)


def test_a_ceiling_made_after_the_limit_is_not_what_is_shaped(flown):  # noqa: F811
    single(flown)
    name = of_axis(flown, 'Z')
    first, more = taken(flown, 'Z').values()
    (limit,) = done(flown, 'combine_sources', source=first, more=more, statistic='envelope', keep=True,
                    derivation=name)
    done(flown, 'response_limits', source='Table', limited='4Z+', statistic='envelope', derivation=name)
    run(flown, name)
    assert ran(flown, name)[-1] == 'shape_profile' and flown[name].steps[-1]['params']['limit'] == limit


def test_the_components_own_event_stops_for_the_choice_of_one_axis_or_a_matrix(system):  # noqa: F811
    derive(system)
    name = derivation(system, 'Cruise')
    said = run(system, name)
    assert 'Derive Single-Axis Specifications' in said and 'Derive Reference Matrix' in said
    done(system, 'derive_reference_matrix', source='Table at Box', more='Run 2 at Box',
         coherence_confidence=0.0, **SAME, derivation=name)
    assert 'accepting, signing and issuing' in run(system, name)
    assert any(each.severity == 'look' for each in still_open(system, 'Cruise'))


def test_a_system_with_several_channels_is_told_what_it_was(system):  # noqa: F811
    assert 'Derive Single-Axis Specifications' not in run(system, 'Record')


def test_one_axis_taken_in_the_components_own_derivation_goes_on_from_there(flown):  # noqa: F811
    name = derivation(flown, 'Cruise')
    for each in ('Table at Box', 'Run 2 at Box'):
        done(flown, 'take_axis', source=each, component='Box', axis='Z', derivation=name)
    made = [entry['name'] for step in flown[name].steps[-2:] for entry in step['produced']]
    assert 'no rule chooses a margin' in run(flown, name)
    read = flown[name].steps[-2]['params']
    assert {read['source'], *read['more'].split('\n')} == set(made)


def test_a_shock_screened_with_its_system_runs_to_the_tolerance_along_an_axis(service):  # noqa: F811
    done(service, 'start_derivation', environment='Service', event='Release', name='System')
    run(service, 'System')
    derive_shocks(service)
    single_z(service)
    name = along_z(service, 'Release')[1]
    assert 'no rule chooses the tolerance' in run(service, name)
    assert ran(service, name)[-1] == 'limit_shocks'
