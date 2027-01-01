"""A project prepared for each operation of a derivation, with a request it takes, and a request
answered as the server answers one: what the tests that try every operation share."""

from __future__ import annotations

import asyncio
import copy
import functools
import json
from types import SimpleNamespace
from typing import Any, NamedTuple

import numpy as np
from issue_checks import accept_no_check

from hertzforge import Project
from hertzforge.core import article_model as am
from hertzforge.core import test_series as ts
from hertzforge.core.brought_in import mark
from hertzforge.core.canonical import choice
from hertzforge.core.data import HARDWARE, Frf, Psd
from hertzforge.core.environment import content_hash
from hertzforge.core.sine import SineSweepSpecification, SineTone
from hertzforge.service import projects
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS, Connection, Service

from . import test_specify_issue as issue
from . import test_specify_mimo as mimo
from . import test_specify_mission as mission
from . import test_specify_random as rnd
from . import test_specify_shock as shock
from . import test_specify_tailor as tailor
from . import test_specify_tones as tones

OPS = {op.id: op for op in OPERATIONS}
F = np.geomspace(20.0, 2000.0, 60)
RECORD = {'derivation': 'Record'}


class Answer(NamedTuple):
    """What a request came to: 'ok', 'refused', or 'crash' for what is no refusal in words."""

    kind: str
    said: str
    views: list


@functools.cache
def _service() -> Service:
    return Service(workers=1)


@functools.cache
def _loop() -> asyncio.AbstractEventLoop:
    return asyncio.new_event_loop()


def ask(project: Project, op: str, agent: str | None = None, preview: bool = False,
        **params: Any) -> Answer:
    """Send one operation as a client does."""
    connection = Connection(_service(), None)
    connection.project, connection.units = projects.OpenProject(project), 'm-kg-N-s'
    connection.agent = None if agent is None else SimpleNamespace(name=agent)

    async def still(_request: Any) -> None:
        return None

    connection.heartbeat = still
    sent = {'op': f'project.{op}', 'params': params, **({'preview': True} if preview else {})}
    try:
        answer = _loop().run_until_complete(connection.project_op(sent))
    except ProtocolError as error:
        return Answer('refused', error.message, [])
    except Exception as error:  # noqa: BLE001 (what the tests look for)
        return Answer('crash', f'{type(error).__name__}: {error}', [])
    return Answer('ok', ' | '.join(_words(answer['views'])), answer['views'])


def _words(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    held = value.values() if isinstance(value, dict) else value \
        if isinstance(value, (list, tuple)) and len(value) < 400 else ()
    return [word for each in held for word in _words(each)]


def done(project: Project, op: str, agent: str | None = None, **params: Any) -> list[str]:
    """`ask`, which has to be taken; the names of what it added."""
    before = set(project)
    answer = ask(project, op, agent, **params)
    assert answer.kind == 'ok', (op, params, answer.said)
    return [name for name in project if name not in before]


def held(project: Project) -> dict[str, Any]:
    """Everything a project holds, to compare: its objects in order, by kind and content, and
    what it says of them."""
    out: dict[str, Any] = {}
    for name, obj in project.items():
        said = {key: getattr(obj, key) for key in ('events', 'specifications', 'tests')
                if isinstance(getattr(obj, key, None), (list, tuple, dict))}
        if hasattr(obj, 'as_dict'):
            said['as_dict'] = obj.as_dict()
        out[name] = (type(obj).__name__, content_hash(obj),
                     json.dumps(said, sort_keys=True, default=str))
    return {'order': list(project), 'objects': out,
            'groups': [list(each) for each in project.object_groups],
            # a file gives a tuple back as a list
            'provenance': json.loads(json.dumps(dict(project.provenance), default=str)),
            'active': project.active_geometry}


def flat(*levels: float, dof: list[str] | None = None) -> Psd:
    """One record at each level, the same at every line."""
    out = Psd(F, np.array(levels, float)[:, None] * np.ones((1, F.size)),
              response_dof=dof or ['1Z+'] * len(levels),
              ordinate_dim='acceleration**2/frequency')
    out.source = HARDWARE
    return out


def life_of(*objects: Any, kind: str = 'random') -> Project:
    """A project of these objects, S1 and on, the sources of an event with a derivation open."""
    project = Project('States')
    for k, obj in enumerate(objects, 1):
        project.add(f'S{k}', obj)
    done(project, 'new_environment', name='Life')
    done(project, 'add_environment_event', environment='Life', event='E', kind=kind,
         duration_s=60.0)
    for k in range(len(objects)):
        done(project, 'add_environment_source', environment='Life', event='E',
             source=f'S{k + 1}', source_class='field')
    done(project, 'start_derivation', environment='Life', event='E', name='Record')
    return project


def _raw(fixture: Any) -> Any:
    """The function behind a pytest fixture, giving copies: a project kept here shares no array
    with a test module, whose tests may change theirs in place."""
    made = fixture._get_wrapped_function() if hasattr(fixture, '_get_wrapped_function') \
        else getattr(fixture, '__wrapped__', fixture)
    return lambda *args: copy.deepcopy(made(*args))


# ---- the prepared projects, each made once ---------------------------------------------------


@functools.cache
def _random() -> tuple[Project, dict]:
    project = _raw(rnd.project)()
    (limit,) = done(project, 'combine_sources', source='Flight 1', more='Flight 2', keep=True,
                    **RECORD)
    (spec,) = done(project, 'shape_profile', max_breakpoints=12, limit=limit, keep=True, **RECORD)
    return project, {'limit': limit, 'spec': spec}


@functools.cache
def _changed() -> tuple[Project, dict]:
    """A source read again from its file after the steps, with another content."""
    project, names = state('random')
    project['Flight 1'].ordinate = project['Flight 1'].ordinate * 1.5
    return project, names


@functools.cache
def _begun() -> tuple[Project, dict]:
    """A derivation with nothing done in it yet."""
    project, _ = state('random')
    done(project, 'start_derivation', environment='Life', event='Cruise', name='Begun')
    return project, {}


@functools.cache
def _issued() -> tuple[Project, dict]:
    project, names = state('random')
    accept_no_check(project)
    done(project, 'issue_derivation', with_open=True, specification=names['spec'], by='A. Person', **RECORD)
    return project, names


@functools.cache
def _revised() -> tuple[Project, dict]:
    """A second revision issued after the first."""
    project, names = state('issued')
    done(project, 'start_derivation', name='Record 2', revises='Record', environment='Life',
         event=project['Record'].event)
    accept_no_check(project)
    done(project, 'issue_derivation', with_open=True, specification=names['spec'], by='A. Person',
         derivation='Record 2', unchanged=True)
    return project, names


@functools.cache
def _no_origin() -> tuple[Project, dict]:
    """A source that does not say whether it was measured."""
    project = Project('States')
    project['S1'] = flat(1.0)
    project['S1'].source = None
    done(project, 'new_environment', name='Life')
    done(project, 'add_environment_event', environment='Life', event='E', kind='random',
         duration_s=60.0)
    done(project, 'add_environment_source', environment='Life', event='E', source='S1',
         source_class='field')
    return project, {}


@functools.cache
def _mission() -> tuple[Project, dict]:
    return _raw(mission.project)(), {}


@functools.cache
def _mimo() -> tuple[Project, dict]:
    project = _raw(mimo.project)()
    h = mimo.some_frfs(3, 3)
    levels = np.einsum('kij,j->ki', np.abs(h) ** 2, [1.0, 2.0, 0.5])
    mimo.levels_and_frfs(project, h, levels, ['101Z+', '102Z+', '103Z+'])
    return project, {}


@functools.cache
def _reference() -> tuple[Project, dict]:
    project, _ = state('mimo')
    (made,) = done(project, 'derive_reference_matrix', source='Run 1', more='Run 2',
                   exponent=7.0, service_seconds=60.0, test_seconds=60.0, margin_db=0.0, **RECORD)
    return project, {'spec': made}


@functools.cache
def _table() -> tuple[Project, dict]:
    return _raw(mimo.table)(), {}


@functools.cache
def _field() -> tuple[Project, dict]:
    return _raw(mimo.field)(_raw(mimo.bar)()), {}


@functools.cache
def _shock() -> tuple[Project, dict]:
    project = _raw(shock.project)()
    limit, spec = shock.shaped(project)
    return project, {'limit': limit, 'spec': spec}


@functools.cache
def _pulse() -> tuple[Project, dict]:
    project, names = state('shock')
    (made,) = done(project, 'synthesize_shock_pulse', specification=names['spec'], **RECORD)
    return project, {'spec': made}


@functools.cache
def _tones() -> tuple[Project, dict]:
    project = _raw(tones.lifted_once)(_raw(tones.two_runs)())
    tones.mixed(project)
    return project, {'spec': 'Mixed Specification'}


@functools.cache
def _replicated() -> tuple[Project, dict]:
    project, _ = state('tones')
    (made,) = done(project, 'replication_reference', source='Run 1', trim='1-9', **RECORD)
    return project, {'spec': made}


@functools.cache
def _tailor() -> tuple[Project, dict]:
    project = copy.deepcopy(tailor.issued())
    done(project, 'new_test_series', environment='Life', name='Series')
    done(project, 'new_tailoring_policy', by='A. Person', deepest_db=30.0, widest_octaves=1.0,
         most=2, name='Full', controls='101Z+', match_gauges='102Z+', change_bands='20-2000; 6; 6',
         feasibility='without_person', notches='without_person', reference='without_person',
         reshape='with_person', basis='As agreed', two_people='required')
    return project, {}


@functools.cache
def _brought() -> tuple[Project, dict]:
    """`_tailor`, its policy as an agent's import brings one."""
    project, names = state('tailor')
    mark(project['Policy'], choice('agent', 'Helper'), 'policy.hforge')
    return project, names


@functools.cache
def _two_drives() -> tuple[Project, dict]:
    return tailor.on_two_drives(), {}


@functools.cache
def _matched() -> tuple[Project, dict]:
    return tailor.with_field_response(up=60.0, down=60.0), {}


@functools.cache
def _enveloped() -> tuple[Project, dict]:
    project, names = state('tailor')
    done(project, 'build_series_envelope', policy='Full', series='Series')
    return project, names


@functools.cache
def _sines_issued() -> tuple[Project, dict]:
    """The sines of a mixed test issued alone, by choice."""
    project, _ = state('tones')
    sines = 'Mixed Specification Sines'
    accept_no_check(project)
    done(project, 'issue_derivation', with_open=True, by='A. Person', specification=sines, **RECORD)
    return project, {'spec': sines}


@functools.cache
def _classical() -> tuple[Project, dict]:
    """A measured half-sine of 11 ms replicated, and issued."""
    t = np.arange(4096) / tones.FS
    pulse = np.where((t > 0.1) & (t < 0.111), 300.0 * np.sin(np.pi * (t - 0.1) / 0.011), 0.0)
    project = tones.lived(('Drop', tones.history(pulse)), kind='replication')
    (made,) = done(project, 'replication_reference', source='Drop', **RECORD)
    accept_no_check(project)
    done(project, 'issue_derivation', with_open=True, by='A. Person', specification=made, **RECORD)
    return project, {'spec': made}


def _is(which: str) -> tuple[Project, dict]:
    project, names = state(which)
    accept_no_check(project)
    done(project, 'issue_derivation', with_open=True, by='A. Person', specification=names['spec'], **RECORD)
    return project, names


def _shakers(module: str) -> tuple[Project, dict]:
    """What one of the modules of several shakers is seeded from, issued."""
    project, name = issue.issued_from(module)
    return project, {'spec': name}


#: the modules whose sources are those of `test_seeds`
SHAKERS = ('mimo_sine', 'mimo_shock', 'mimo_mixed', 'mimo_twr', 'playback')


@functools.cache
def _spelled() -> tuple[Project, dict]:
    """One channel of two sources, as two recorders spell it."""
    return life_of(flat(1.0, dof=['Vib_Z']), flat(2.0, dof=['VIB Z'])), {}


@functools.cache
def _accepted() -> tuple[Project, dict]:
    project, names = state('random')
    project['Record'].accept('Something seen', 'A. Person')
    return project, names


@functools.cache
def _listed() -> tuple[Project, dict]:
    """A line a person added to the sheet's list."""
    project, names = state('random')
    project['Record'].add_sheet_line('The bay was empty.', 'A. Person')
    return project, names


@functools.cache
def _changed() -> tuple[Project, dict]:
    """A source replaced since the steps that read it."""
    project, names = state('random')
    project['Flight 1'].ordinate = project['Flight 1'].ordinate * 1.1
    return project, names


@functools.cache
def _map() -> tuple[Project, dict]:
    project, names = state('table')
    done(project, 'declare_component', name='Box', geometry='Fixture',
         interface_points='1\n2\n3\n4')
    done(project, 'declare_region', name='Face', channels='\n'.join(
        f'{node}{axis}+' for node in (1, 2, 3) for axis in 'XYZ'))
    done(project, 'make_component_map', component='Box', region='Face', geometry='Fixture',
         give='interface_points', bands='rigid', name='Map', keep=True)
    return project, names


@functools.cache
def _gauge_tones() -> tuple[Project, dict]:
    project, names = state('map')
    dofs = project['Map'].inputs
    project.add('Hums', SineSweepSpecification(
        [SineTone.dwell('Hum', 40.0, np.arange(1.0, len(dofs) + 1.0), 10.0)], dofs, 'acceleration',
        'm/s**2'))
    return project, names


@functools.cache
def _at_component() -> tuple[Project, dict]:
    project, names = state('map')
    done(project, 'derive_for_component', environment='Life', map='Map', keep=True)
    (source,) = project['Box in Life'].event('Cruise')['sources']
    return project, {**names, 'mapped': source['object']}


@functools.cache
def _on_fixture() -> tuple[Project, dict]:
    """A component with its three axes taken, its simulated FRFs from the motion of its fixture's base,
    and a field level at the one response point they have."""
    project, _names = state('at component')
    done(project, 'derive_single_axis', environment='Box in Life', keep=True)
    names = {axis: project[f'Box in Life along {axis}'].event(f'Cruise along {axis}')['sources'][0]['object']
             for axis in 'XYZ'}
    f = np.asarray(project[names['X']].abscissa)
    frfs = Frf(f, np.full((3, f.size), 2.0 + 0j), response_dof=['50Z+'] * 3,
               reference_dof=['X+', 'Y+', 'Z+'], ordinate_dim='acceleration/acceleration')
    frfs.source = HARDWARE
    project.add('On Fixture', frfs)
    level = Psd(f, np.full((1, f.size), 1.0), response_dof=['50Z+'], ordinate_dim='acceleration**2/frequency')
    level.interpolation, level.source = 'bin', HARDWARE
    project.add('Field at Point', level)
    record = next(name for name, each in project.items() if type(each).__name__ == 'DerivationRecord'
                  and each.environment == 'Box in Life along X')
    return project, {**names, 'record': record}


def mass(kilograms: float, frequency=F) -> Frf:
    """The simulated apparent weight of a rigid mass along Z at a point: its mass at every line."""
    out = Frf(frequency, np.full((1, len(frequency)), kilograms, dtype=complex), response_dof=['1Z+'],
              reference_dof=['1Z+'], ordinate_dim='force/acceleration')
    out.source = HARDWARE
    return out


@functools.cache
def _unloaded() -> tuple[Project, dict]:
    """A record taken with nothing in a component's place, along the one axis it has, with simulated
    apparent weights of the component and of the structure."""
    project, names = state('component')
    done(project, 'state_stood', component='Box', environment='Life', event='Cruise', source='Flight 1',
         stood='nothing')
    f = np.asarray(project['Flight 1'].abscissa)
    project.add('Box Weight', mass(5.0, f))
    project.add('Mount Weight', mass(5.0, f))
    return project, names


@functools.cache
def _component() -> tuple[Project, dict]:
    project, names = state('random')
    done(project, 'declare_component', name='Box', interface_points='Foot: 0, 0, 0 m')
    return project, names


STATES = {
    'component': _component, 'at component': _at_component, 'on fixture': _on_fixture, 'unloaded': _unloaded, 'map': _map, 'gauge tones': _gauge_tones, 'brought': _brought, 'accepted': _accepted, 'changed': _changed,
    'spelled': _spelled, 'listed': _listed,
    'begun': _begun, 'revised': _revised, 'no origin': _no_origin,
    'random': _random, 'issued': _issued, 'mission': _mission, 'mimo': _mimo,
    'reference': _reference, 'table': _table, 'field': _field, 'shock': _shock, 'pulse': _pulse,
    'tones': _tones, 'replicated': _replicated, 'tailor': _tailor,
    'two drives': _two_drives, 'matched': _matched, 'enveloped': _enveloped,
    'sines issued': _sines_issued, 'pulse issued': _classical,
    **{f'{each} issued': functools.cache(functools.partial(_is, each))
       for each in ('reference', 'shock', 'tones', 'replicated')},
    **{f'{each} issued': functools.cache(functools.partial(_shakers, each)) for each in SHAKERS},
}


def state(name: str) -> tuple[Project, dict]:
    """A copy of a prepared project, and the names of what is in it."""
    project, names = STATES[name]()
    return copy.deepcopy(project), dict(names)


_ONE = {'specification': 'Spec', 'article_model': 'Bracket'}
#: for each operation, the project it is tried on and a request it takes; '{name}' is one of the
#: names the project was prepared with, and '{path}' a file of the test's own
REQUESTS: dict[str, tuple[str, dict[str, Any]]] = {
    'new_environment': ('random', {'name': 'Other'}),
    'declare_component': ('random', {'name': 'Box', 'interface_points': 'Foot: 0, 0, 0 m\n'
                                     'Toe: 1, 0, 0 m', 'mass': 2.0}),
    'state_stood': ('component', {'component': 'Box', 'environment': 'Life', 'event': 'Cruise',
                                  'source': 'Flight 1', 'stood': 'mass_simulator'}),
    'declare_region': ('random', {'name': 'Mounting face', 'channels': '1Z+'}),
    'make_component_map': ('map', {'component': 'Box', 'region': 'Face', 'geometry': 'Fixture',
                                   'give': 'interface', 'keep': True, 'first_mode': 200.0,
                                   'basis': 'As the last test', 'bands':
                                   '20-60: rigid\n60-100: stated 0.01 g^2/Hz and 2 (rad/s^2)^2/Hz'}),
    'compare_component_routes': ('map', {
        'source': 'Table', 'component': 'Box', 'region': 'Face', 'geometry': 'Fixture',
        'give': 'interface_points'}),
    'check_component_map': ('map', {'map': 'Map', 'against': 'Table', 'records': 'Table'}),
    'map_to_component': ('map', {'source': 'Table', 'map': 'Map', **RECORD}),
    'map_tones': ('gauge tones', {'source': 'Hums', 'map': 'Map', **RECORD}),
    'add_expansion_allowance': ('random', {'specification': '{spec}', 'allowance': '3',
                                           'basis': 'As the last test', 'keep': True, **RECORD}),
    'derive_for_component': ('map', {'environment': 'Life', 'map': 'Map', 'keep': True}),
    'derive_single_axis': ('at component', {'environment': 'Box in Life', 'keep': True}),
    'compare_component_test': ('on fixture', {
        'specification': '{X}', 'more': '{Y}\n{Z}', 'frfs': 'On Fixture', 'field': 'Field at Point',
        'exponent': 7.0, 'derivation': '{record}'}),
    'correct_mass_loading': ('unloaded', {
        'source': 'Flight 1', 'component': 'Box', 'item': 'Box Weight', 'structure': 'Mount Weight', **RECORD}),
    'take_axis': ('at component', {'source': '{mapped}', 'component': 'Box', 'axis': 'X', **RECORD}),
    'add_environment_event': ('random', {'environment': 'Life', 'event': 'Dash',
                                         'kind': 'random', 'duration_s': 10.0, 'occurrences': 2}),
    'edit_environment_event': ('random', {'environment': 'Life', 'event': 'Cruise',
                                          'occurrences': 3}),
    'remove_environment_event': ('random', {'environment': 'Life', 'event': 'Cruise'}),
    'add_environment_source': ('random', {'environment': 'Life', 'source': 'Model',
                                          'event': 'Cruise', 'source_class': 'model'}),
    'same_channels': ('spelled', {'environment': 'Life', 'event': 'E', 'source': 'S2',
                                   'pairs': 'VIB Z = Vib_Z', 'by': 'A. Person'}),
    'import_files': ('random', {'paths': '{path}.csv'}),
    'set_source_origin': ('no origin', {'environment': 'Life', 'event': 'E', 'name': 'S1',
                                        'origin': 'measured'}),
    'remove_environment_source': ('random', {'environment': 'Life', 'event': 'Cruise',
                                             'name': 'Flight 2'}),
    'answer_changed_source': ('changed', {'source': 'Flight 1', 'use': 'changed',
                                          'by': 'A. Person', **RECORD}),
    'compare_revisions': ('revised', {'revision': '{spec} Revision B'}),
    'plan_specifications': ('random', {'environment': 'Life'}),
    'start_derivation': ('random', {'environment': 'Life', 'event': 'Cruise', 'name': 'Two'}),
    'derivation_stages': ('random', RECORD),
    'add_derivation_step': ('random', {'stage': 'shape', 'operation': 'By hand',
                                       'reads': '{limit}', 'produced': '{spec}', **RECORD}),
    'accept_derivation_finding': ('random', {
        'finding': 'Cannot be screened (Flight 1): It has no time history to look for faults in',
        'by': 'A. Person', 'text': 'Looked at', **RECORD}),
    'confirm_brought_in': ('brought', {'object': 'Policy', 'by': 'A. Person'}),
    'issue_derivation': ('random', {'specification': '{spec}', 'by': 'A. Person',
                                    'with_open': True, **RECORD}),
    'replay_derivation': ('random', RECORD),
    'withdraw_acceptance': ('accepted', {'finding': 'Something seen', 'by': 'A. Person', **RECORD}),
    'sheet_assumptions': ('listed', RECORD),
    'add_assumption': ('random', {'text': 'The bay was empty.', 'by': 'A. Person', **RECORD}),
    'take_back_assumption': ('listed', {'line': '1', 'by': 'A. Person', **RECORD}),
    'set_test_duration': ('random', {'specification': '{spec}', 'preset': 'nasa_qualification',
                                     **RECORD}),
    'set_number_of_shocks': ('shock', {'specification': '{spec}', 'number_of_shocks': 3,
                                       **RECORD}),
    'bring_up_to_date': ('changed', RECORD),
    'remove_derivation_step': ('random', {'step': 1, 'by': 'A. Person', **RECORD}),
    'undo_last_step': ('random', {'by': 'A. Person', **RECORD}),
    'run_all_stages': ('begun', {'keep': True, 'derivation': 'Begun'}),
    'open_findings': ('random', RECORD),
    'check_feasibility': ('random', {'specification': '{spec}', 'acceleration': 500.0,
                                     'stroke': 0.01, 'velocity': 1.0, 'force': 1000.0,
                                     'moving_mass': 5.0}),
    'issue_to_random': ('issued', {'specification': '{spec}'}),
    'issue_to_sine': ('sines issued', {'specification': '{spec}'}),
    'issue_to_mixed': ('tones issued', {'specification': '{spec}'}),
    'issue_to_srs': ('shock issued', {'specification': '{spec}'}),
    'issue_to_classical_shock': ('pulse issued', {'specification': '{spec}'}),
    'issue_to_twr': ('replicated issued', {'specification': '{spec}'}),
    **{f'issue_to_{each}': (f'{each} issued', {'specification': '{spec}'}) for each in SHAKERS},
    'issue_to_mimo_random': ('reference issued', {'specification': '{spec}'}),
    'derive_reference_matrix': ('mimo', {'source': 'Run 1', 'more': 'Run 2', 'exponent': 7.0,
                                         'service_seconds': 600.0, 'test_seconds': 60.0,
                                         'margin_db': 3.0, **RECORD}),
    'derive_limit_rebuild': ('mimo', {'source': 'Run 1', 'more': 'Run 2', **RECORD}),
    'response_limits': ('mimo', {'source': 'Run 1', 'more': 'Run 2', 'limited': '3Z+', **RECORD}),
    'reference_from_levels': ('mimo', {'source': 'Levels', 'cross': 'independent_drives',
                                       'frfs': 'Lab FRFs', **RECORD}),
    'derive_table_reference': ('table', {
        'source': 'Table', 'geometry': 'Fixture', 'reference_point': '0.2, 0.15, 0',
        'states': '6dof', 'exponent': 7.0, 'service_seconds': 60.0, 'test_seconds': 60.0,
        **RECORD}),
    'expand_field': ('field', {'source': 'Field', 'controls': '6, 23', 'allowed_db': 3.0,
                               'shapes': 'Bar Modes', 'bands': mimo.BANDS, 'rule': 'nearest',
                               'nearest': 10, **RECORD}),
    'choose_gauges_and_controls': ('field', {
        'shapes': 'Bar Modes', 'gauges': 12, 'controls': 4, 'bands': mimo.BANDS,
        'rule': 'nearest', 'nearest': 6}),
    'preview_lab_test': ('mimo', {'target': 'Run 1', 'frfs': 'Lab FRFs'}),
    'write_reference_folder': ('reference', {'specification': '{spec}', 'folder': '{path}',
                                             **RECORD}),
    'new_tailoring_policy': ('tailor', {'by': 'A. Person', 'deepest_db': 30.0,
                                        'widest_octaves': 1.0, 'most': 2, 'name': 'Mine',
                                        'notches': 'without_person', 'basis': 'As agreed',
                                        'two_people': 'required'}),
    'tailor_specification': ('tailor', {'article_model': 'Bracket', 'limits': '102Z+: 1.0',
                                        **RECORD}),
    'attach_article_model': ('tailor', _ONE),
    'tailor_controls': ('tailor', {'controls': '101Z+', 'policy': 'Full', **_ONE}),
    'tailor_reference': ('two drives', {'cross': 'measured', 'policy': 'Policy', **_ONE}),
    'tailor_levels': ('matched', dict(tailor.RESHAPE)),
    'tailor_notches': ('tailor', {'limits': '102Z+: 1.0', **_ONE}),
    'tailor_feasibility': ('tailor', _ONE),
    'tailor_response': ('tailor', _ONE),
    'new_test_series': ('tailor', {'environment': 'Life', 'name': 'Another'}),
    'add_series_test': ('tailor', {'series': 'Series', 'specification': 'Spec',
                                   'name': 'Second'}),
    'edit_series_test': ('tailor', {'series': 'Series', 'test': 'Spec', 'axis': 'Z',
                                    'levels': '-12: 60, 0: 600'}),
    'set_series_terms': ('tailor', {'series': 'Series', 'on_drifted': 'step'}),
    'sign_test_series': ('tailor', {'policy': 'Policy', 'series': 'Series',
                                    'phase': 'before_measuring', 'by': 'A. Person'}),
    'build_series_envelope': ('tailor', {'policy': 'Full', 'series': 'Series'}),
    'check_series_envelope': ('enveloped', {'series': 'Series', 'specification': 'Spec'}),
    'series_needs': ('tailor', {'series': 'Series'}),
    'pretest_exposure': ('tailor', {'article_model': 'Bracket', 'series': 'Series',
                                    'test': 'Spec', 'b': 6.0, 'q': 10.0}),
    'write_test_series': ('tailor', {'series': 'Series', 'path': '{path}'}),
    'import_article_model': ('tailor', {'path': '{path}', 'name': 'Brought in'}),
    'set_model_ledger': ('tailor', {'article_model': 'Bracket', 'path': '{path}'}),
    'read_test_series': ('tailor', {'path': '{path}', 'name': 'Brought in'}),
    'remove_series_test': ('tailor', {'series': 'Series', 'test': 'Spec'}),
    'test_series': ('tailor', {'series': 'Series'}),
    # the steps of the other areas, which the record keeps the same way
    'derive_specification': ('random', {'source': 'Flight 1', 'more': 'Flight 2', **RECORD}),
    'combine_sources': ('random', {'source': 'Flight 1', 'more': 'Flight 2', 'keep': True,
                                   **RECORD}),
    'shape_profile': ('random', {'limit': '{limit}', 'max_breakpoints': 12, 'keep': True, **RECORD}),
    'add_margin': ('random', {'specification': '{spec}', 'margin_db': 3.0, 'reason': 'Program',
                              **RECORD}),
    'damage_test': ('mission', {
        'test_duration': 60.0, 'allowed_db': 20.0, 'b': 6.0, 'q': 10.0, 'basis': 'stated',
        'per_octave': 3, 'steady_gaussian': True, 'keep': True, **RECORD}),
    'compress_test': ('mission', {
        'source': 'Cruise PSD', 'test_duration': 300.0, 'exponent': 6.0,
        'convention': 'rms_exponent', 'q': 10.0, 'basis': 'stated', 'allowed_db': 20.0,
        'per_octave': 3, 'steady_gaussian': True, 'keep': True, **RECORD}),
    'life_damage': ('mission', {'b': 6.0, 'q': 10.0, 'basis': 'stated', 'per_octave': 3,
                                'steady_gaussian': True, 'keep': True, **RECORD}),
}


def _files_of(op: str, project: Project, path: Any) -> None:
    """What an operation reads from a file, written at `path`."""
    if op == 'import_article_model':
        am.write(project['Bracket'], path)
    elif op == 'set_model_ledger':
        model = copy.deepcopy(project['Bracket'])
        model.set_ledger(am.checked_now(model, 'drifted'))
        path.write_text(json.dumps(model.ledger))
    elif op == 'import_files':
        path.with_name(f'{path.name}.csv').write_text('Time (s),Vib_Z (g)\n' + '\n'.join(
            f'{k / 100:.2f},{k % 7}' for k in range(200)) + '\n')
    elif op == 'read_test_series':
        ts.write(project['Series'], path)


def request(op: str, path: Any = '') -> tuple[Project, dict[str, Any]]:
    """A project prepared for an operation and a request it takes."""
    which, params = REQUESTS[op]
    project, names = state(which)
    if path and not path.exists():
        _files_of(op, project, path)
    if op == 'issue_derivation':
        accept_no_check(project)
    return project, {key: value.format(path=path, **names) if isinstance(value, str) else value
                     for key, value in params.items()}
