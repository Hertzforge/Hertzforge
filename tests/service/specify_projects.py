"""One prepared project for each area of Specify, with a request to each of its operations that
is answered: what a test that has to run every operation starts from."""

from __future__ import annotations

import copy
import functools

from hertzforge.service import (
    ops_environment,
    ops_specify,
    ops_specify_allowance,
    ops_specify_check,
    ops_specify_component,
    ops_specify_component_test,
    ops_specify_derive_component,
    ops_specify_flow,
    ops_specify_issue,
    ops_specify_map,
    ops_specify_map_check,
    ops_specify_map_tones,
    ops_specify_mass_loading,
    ops_specify_mimo,
    ops_specify_mission,
    ops_specify_names,
    ops_specify_random,
    ops_specify_redo,
    ops_specify_response_limits,
    ops_specify_screen,
    ops_specify_several,
    ops_specify_shock,
    ops_specify_sine,
    ops_specify_sine_track,
    ops_specify_single_axis,
    ops_specify_tailor,
    ops_specify_tones,
)

from . import specify_states as states
from . import test_specify_mission as mission_tests
from . import test_specify_random as random_tests
from . import test_specify_screen as screen_tests
from . import test_specify_shock as shock_tests
from . import test_specify_sine as sine_tests
from . import test_specify_tones as tone_tests

#: the modules whose operations these are
#: the modules whose requests are `specify_states`'
RECORDED = (ops_environment, ops_specify_allowance, ops_specify_check, ops_specify_component,
            ops_specify_component_test, ops_specify_derive_component, ops_specify_flow, ops_specify_issue,
            ops_specify_map, ops_specify_map_check, ops_specify_mass_loading, ops_specify_mimo, ops_specify_names,
            ops_specify_redo, ops_specify_response_limits, ops_specify_map_tones, ops_specify_single_axis,
            ops_specify_tailor)
MODULES = (*RECORDED, ops_specify, ops_specify_mission, ops_specify_random, ops_specify_screen,
           ops_specify_several, ops_specify_shock, ops_specify_sine,
           ops_specify_sine_track, ops_specify_tones)
OPERATIONS = {op.id.removeprefix('project.'): op for module in MODULES
              for op in module.OPERATIONS}


def _made_by(fixture, *args):
    """What a fixture of another module gives, called as the function it is."""
    return fixture._get_wrapped_function()(*args)


@functools.cache
def _random():
    project = _made_by(random_tests.project)
    limit, _ = random_tests.combine(project)
    profile, _ = random_tests.make(project, random_tests.SHAPE, max_breakpoints=12, limit=limit, derivation='Record')
    return project, {'limit': limit, 'profile': profile}


@functools.cache
def _mission():
    project = _made_by(mission_tests.project)
    test, _ = mission_tests.make(project, 'project.damage_test', test_duration=60.0,
                                 **{**mission_tests.TEST, 'allowed_db': 20.0})
    return project, {'test': test}


@functools.cache
def _shock():
    project = shock_tests.service()
    limit, profile = shock_tests.shaped(project)
    return project, {'limit': limit, 'profile': profile}


@functools.cache
def _sine():
    project = sine_tests.service()
    profile, _ = sine_tests.to_profile(project)
    limit = project.provenance[profile]['source']
    return project, {'limit': limit, 'profile': profile}


@functools.cache
def _swept():
    return sine_tests.with_records('Run 1'), {}


@functools.cache
def _flight():
    project = shock_tests.service()
    project.add('Flight', shock_tests.flight())
    return project, {}


@functools.cache
def _tones():
    project = _made_by(tone_tests.lifted_once, _made_by(tone_tests.two_runs))
    tone_tests.mixed(project)
    return project, {}


@functools.cache
def _screen():
    project = _made_by(screen_tests.screened, _made_by(screen_tests.project))
    return project, {'spike': screen_tests.number(project, 'spike')}


_SHOCKS = {'source': 'Drop A', 'more': 'Drop B', 'per_octave': '12', 'low': 25.0, 'high': 2000.0}
_LIFE = {**mission_tests.LIFE, 'keep': True}
_FLIGHTS = {'source': 'Flight 1', 'more': 'Flight 2'}

#: by operation, the project it runs on and its request, where a name in braces is one of what
#: was made on the way
REQUESTS = {
    'derive_specification': (_random, _FLIGHTS),
    'combine_sources': (_random, {**_FLIGHTS, 'keep': True}),
    'shape_profile': (_random, {'limit': '{limit}', 'keep': True, 'max_breakpoints': 12}),
    'add_margin': (_random, {'specification': '{profile}', 'margin_db': 3.0,
                             'reason': 'Program'}),
    'workmanship_floor': (_random, {'specification': '{profile}', 'floor': 'free',
                                    'levels': '20: 0.5\n2000: 0.5', 'unit': 'g2',
                                    'reason': 'Program'}),
    'screen_data': (_screen, {'source': 'Flight'}),
    'screen_findings': (_screen, {'data': 'Flight Screened'}),
    'apply_finding_action': (_screen, {'data': 'Flight Screened', 'findings': '{spike}',
                                       'action': 'keep'}),
    'suggest_reduction': (_screen, {'source': 'Flight Screened'}),
    'reduce_data': (_screen, {'source': 'Flight Screened'}),
    'life_damage': (_mission, _LIFE),
    'damage_test': (_mission, {**_LIFE, 'test_duration': 60.0, 'allowed_db': 20.0}),
    'compress_test': (_mission, {**mission_tests.RULE, 'source': 'Cruise PSD',
                                 'test_duration': 300.0, 'allowed_db': 20.0, 'keep': True}),
    'damage_test_margin': (_mission, {'source': '{test}', 'preset': 'free', 'decibels': 2.0,
                                      'keep': True}),
    'suggest_test_track': (_mission, {'environment': 'Life', 'event': 'Cruise'}),
    'suggest_shock_settings': (_shock, {'source': 'Drop A', 'more': 'Drop B'}),
    'screen_shocks': (_shock, _SHOCKS),
    'propose_shocks': (_flight, {'source': 'Flight', 'accept': 'clear'}),
    'propose_shocks_of_several': (_flight, {'records': 'Flight'}),
    'condition_shocks': (_shock, {'source': 'Drop A', 'high_pass': 2.0}),
    'reduce_shocks': (_shock, _SHOCKS),
    'limit_shocks': (_shock, _SHOCKS),
    'shape_shock': (_shock, {'limit': '{limit}', 'tolerance': 'MIL-STD-810H', 'dof': '1Z+'}),
    'margin_shock': (_shock, {'specification': '{profile}', 'margin_db': 3.0, 'why': 'Program'}),
    'synthesize_shock_pulse': (_shock, {'specification': '{profile}'}),
    'replicate_shock': (_shock, {'source': 'Drop A'}),
    'track_sweep': (_swept, {'source': 'Run 1', **sine_tests.SWEPT}),
    'limit_sines': (_sine, {'source': 'Report', 'more': 'Model', 'statistic': 'envelope'}),
    'shape_sine': (_sine, {'limit': '{limit}'}),
    'margin_sine': (_sine, {'source': '{profile}', 'margin_db': 3.0, 'why': 'Program'}),
    'notch_sine': (_sine, {'source': '{profile}', 'how': 'hand', 'center_hz': 100.0,
                           'width_hz': 10.0, 'depth_db': 6.0, 'why': 'Program'}),
    'sweep_sine': (_sine, {'source': '{profile}', 'rate': '2 oct/min', 'sweeps': 2,
                           'alarm_db': 1.5, 'abort_db': 3.0}),
    'find_tones': (_tones, {'source': 'Run 1', 'more': 'Run 2'}),
    'lift_tones': (_tones, {'source': 'Run 1', 'more': 'Run 2', 'classes': tone_tests.CLASSES}),
    'mixed_specification': (_tones, {'floor': 'Run 1 Floor Derived Specification',
                                     'tones': 'Tones of Run 1'}),
    'margin_on_tones': (_tones, {'floor': 'Mixed Specification',
                                 'tones': 'Mixed Specification Sines', 'margin_db': 3.0}),
    'replication_reference': (_tones, {'source': 'Run 1', 'trim': '1-9'}),
}

_OF_STATES = {op.id.removeprefix('project.') for module in RECORDED for op in module.OPERATIONS}
REQUESTS.update({op: request for op, request in states.REQUESTS.items() if op in _OF_STATES})


def asked(op, path=''):
    """A project of its own and a request `op` answers there, which reads or writes at `path`."""
    if op in _OF_STATES:
        return states.request(op, path)
    maker, params = REQUESTS[op]
    project, names = maker()
    params = {key: value.format(**names) if isinstance(value, str) else value
              for key, value in params.items()}
    if any(param.name == 'derivation' for param in OPERATIONS[op].params):
        params['derivation'] = 'Record'
    return copy.deepcopy(project), params
