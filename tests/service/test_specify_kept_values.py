"""What a person states in a form is what runs: over a value an earlier step keeps, also where it is
the field's default. What is kept is listed for the form to show, and what is said to have run is
read back from the step."""

from __future__ import annotations

import copy
import json

import pytest

from hertzforge.service import kept_values, projects
from hertzforge.service import ops_specify_screen as screen
from hertzforge.service import ops_specify_shock as shock
from hertzforge.service import ops_specify_tones as tones
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS, Connection

from . import specify_states as states
from . import test_specify_shock as shocks
from . import test_specify_tones as toned

OPS = {op.id.removeprefix('project.'): op for op in OPERATIONS}
LIMIT = {'statistic': 'envelope'}
#: a value of each field that can be kept, other than its default, and what else it needs
OTHER = {
    'dofs': '1Z+', 'per_octave': '6', 'q': 25.0, 'low': 30.0, 'high': 1500.0, 'pyroshock': True,
    'full_scale': 2e4, 'known_change': '1Z+ 2.0 m/s', 'crest': 20.0,
    'statistic': 'envelope', 'coverage': 0.9, 'confidence': 0.6, 'k': 2.5, 'sigma_db': 3.0,
    'floor': 'SMC-S-016', 'reject': 'Drop A event 1, 1Z+', 'restore': 'Drop A event 1, 1Z+',
    'band_low': 50.0, 'band_high': 900.0, 'weights': 'Drop A: 2.0', 'adders': 'Drop A: 1.0',
    'rise_db': 30.0, 'threshold': 40.0, 'separation': 0.02, 'shortest': 0.003, 'longest': 0.5,
    'lead': 0.01, 'tail': 0.06, 'window': 0.002,
}
SCREENED = {'signal': 'tones', 'lowest_hz': 10.0, 'highest_hz': 90.0, 'quiet_from_s': 0.1,
            'quiet_to_s': 0.4, 'full_scale': 2e4, 'interval_s': 0.0019, 'shared': '1, 2'}
FOUND = {'statistic': 'mean', 'coverage': 0.9, 'confidence': 0.6, 'sigma_db': 3.0,
         'tracked': 'record', 'classes': toned.CLASSES, 'records': '1', 'more_records': '1', 'resolution': 2.0, 'rise_db': 7.0, 'band': '20-1500',
         'leave_out': '400-410', 'match_percent': 3.0, 'follow': True}


def send(project, op, preselected=(), preview=False, **params):
    """One operation as the shell sends it: the views, or the refusal."""
    connection = Connection(states._service(), None)
    connection.project, connection.units = projects.OpenProject(project), 'm-kg-N-s'
    connection.agent = None

    async def still(_request):
        return None

    connection.heartbeat = still
    return states._loop().run_until_complete(connection.project_op({
        'op': f'project.{op}', 'params': params, 'preselected': list(preselected),
        **({'preview': True} if preview else {})}))['views']


def understood(views):
    return {row['label']: row['value'] for each in views if each.get('title') == 'Values as understood'
            for row in each['rows']}


def listed(project, op, name):
    """The rows of the stages view for a field of a form."""
    (table,) = [each for each in send(project, 'derivation_stages', derivation='Record')
                if each.get('title') == kept_values.TITLE] or [{'rows': []}]
    return [dict(zip(kept_values.COLUMNS, row, strict=True)) for row in table['rows']
            if row[0] == f'project.{op}' and row[1] == name]


def flat_drops():
    return shocks.service()


BEFORE = {'per_octave': '12', 'low': 25.0, 'high': 2000.0, 'source': 'Drop A', 'more': 'Drop B',
          'derivation': 'Record'}


def cases():
    for op, earlier in (('reduce_shocks', 'screen_shocks'), ('screen_shocks', 'reduce_shocks'),
                        ('limit_shocks', 'reduce_shocks')):
        yield from ((op, earlier, param.name) for param in shock.READ[2:])
    # an event is restored only where its rejection was accepted; it is kept by the same lines
    yield from (('limit_shocks', 'limit_shocks', param.name) for param in shock.LIMITED_BY
                if param.name != 'restore')


@pytest.mark.parametrize(('op', 'earlier', 'name'), list(cases()))
def test_a_typed_default_stands_over_a_kept_value_of_a_shock(op, earlier, name):
    param = next(each for each in OPS[op].params if each.name == name)
    typed = '12' if name == 'per_octave' else param.default
    other = OTHER[name]
    project = flat_drops()
    limit = {} if op != 'limit_shocks' or name == 'statistic' else \
        {'statistic': {'coverage': 'tolerance', 'confidence': 'tolerance', 'sigma_db': 'tolerance',
                       'k': 'mean_k', 'weights': 'mean_k'}.get(name, 'envelope')}
    if name.startswith('band_'):
        limit |= {'band_low': 50.0, 'band_high': 900.0}
    send(project, earlier, **{**BEFORE, **(limit if op == earlier else {}), name: other})
    held = project['Record'].steps[-1]['params'][name]
    assert held != typed
    kept = listed(project, op, name)
    if name in ('weights', 'adders', 'reject'):
        assert other in [each['Value'] for each in kept], 'each record by its own lines'
    else:
        assert kept and all(json.loads(each['Value']) == held if not isinstance(held, str)
                            else each['Value'] == held for each in kept)
    assert {each['Step'] for each in kept} == {'1'}

    again = copy.deepcopy(project)
    rest = {key: value for key, value in BEFORE.items() if key != name}
    limit = {key: value for key, value in limit.items() if key != name}
    sent = {**rest, **limit, **({name: typed} if name == 'per_octave' else {})}
    views = send(again, op, preselected=[name] if name in sent else [], **sent)
    step = again['Record'].steps[-1]
    assert step['params'][name] == held, 'nobody touched the field'
    assert 'kept from step 1' in str(understood(views)), views[-1]

    both = {'band_low': 0.0, 'band_high': 0.0} if name.startswith('band_') else {}
    views = send(project, op, **{**rest, **limit, **both, name: typed})
    step = project['Record'].steps[-1]
    assert step['params'][name] == typed, 'what is typed is what runs'
    assert step['chosen'][name]['by'] == 'person'
    said = understood(views)
    assert not any('kept' in words for words in said.values())


def test_the_q_typed_is_the_q_that_runs_and_the_one_said():
    project = flat_drops()
    send(project, 'reduce_shocks', **BEFORE, q=25.0)
    preview = send(project, 'limit_shocks', preview=True, **BEFORE, **LIMIT, q=10.0)
    ran = send(project, 'limit_shocks', **BEFORE, **LIMIT, q=10.0)
    assert project['Record'].steps[-1]['params']['q'] == 10.0
    assert understood(preview)['Q'] == understood(ran)['Q'] == '10'
    assert 'Kept "Q"' not in str(ran)


def test_what_is_kept_is_said_in_the_preview_and_the_run():
    project = flat_drops()
    send(project, 'reduce_shocks', **BEFORE, q=25.0, pyroshock=True)
    for preview in (True, False):
        said = understood(send(project, 'limit_shocks', preview=preview, **BEFORE, **LIMIT))
        assert said['Q'] == '25, kept from step 1'
        assert said['Pyroshock'] == 'Yes, kept from step 1'


@pytest.mark.parametrize('name', [each.name for each in shock.FIND[1:]])
def test_a_typed_default_stands_over_a_kept_size_of_the_search(name):
    from .specify_projects import _flight

    project = copy.deepcopy(_flight()[0])
    param = next(each for each in OPS['propose_shocks'].params if each.name == name)
    other = 0.5 if name == 'floor' else '1X+' if name == 'dofs' else OTHER[name]
    if name == 'dofs':
        other = str(project['Flight'].response_dof[0])
    read = {'source': 'Flight', 'accept': 'clear', 'derivation': 'Record'}
    send(project, 'propose_shocks', **read, **{name: other})
    held = project['Record'].steps[-1]['params'][name]
    assert held != param.default and listed(project, 'propose_shocks', name)
    assert listed(project, 'propose_shocks_of_several', name)
    send(project, 'propose_shocks', **read, **{name: param.default})
    assert project['Record'].steps[-1]['params'][name] == param.default


def test_a_threshold_stated_one_way_drops_the_one_kept_the_other_way():
    from .specify_projects import _flight

    project = copy.deepcopy(_flight()[0])
    read = {'source': 'Flight', 'accept': 'clear', 'derivation': 'Record'}
    send(project, 'propose_shocks', **read, rise_db=30.0)
    send(project, 'propose_shocks', **read, threshold=40.0)
    step = project['Record'].steps[-1]
    assert (step['params']['rise_db'], step['params']['threshold']) == (0.0, 40.0)


@pytest.mark.parametrize('name', list(screen.STATED))
def test_a_typed_default_stands_over_a_kept_setting_of_a_screen(name):
    from . import test_specify_screen as screened

    param = next(each for each in OPS['screen_data'].params if each.name == name)
    project = screened.life({'Flight': screened.history(screened.noise(2))})
    more = {'quiet_from_s': 0.1, 'quiet_to_s': 0.4} if name.startswith('quiet') else {}
    if name == 'highest_hz':
        more = {'signal': 'shock'}
    read = {'source': 'Flight', 'derivation': 'Record'}
    send(project, 'screen_data', **read, **{**more, name: SCREENED[name]})
    held = project['Record'].steps[-1]['params'][name]
    (kept,) = listed(project, 'screen_data', name)
    assert held != param.default and kept['Object'] == 'Flight'
    typed = {name: param.default}
    if name.startswith('quiet'):
        typed = {'quiet_from_s': 0.0, 'quiet_to_s': 0.0}
    send(project, 'screen_data', **read, **typed)
    ran = project['Record'].steps[-1]['params'][name]
    # a blank kind is read from the record, and the step holds what it was read as
    assert ran == ('random' if name == 'signal' else param.default)


@pytest.mark.parametrize('name', [each.name for each in tones.FINDER
                                  if each.name not in ('source', 'more')])
def test_a_typed_default_stands_over_what_find_tones_was_told(name):
    param = next(each for each in OPS['lift_tones'].params if each.name == name)
    project = toned.two_runs.__wrapped__() if hasattr(toned.two_runs, '__wrapped__') \
        else states._raw(toned.two_runs)()
    read = {'source': 'Run 1', 'more': 'Run 2', 'derivation': 'Record'}
    more = {'statistic': 'tolerance'} if name in ('coverage', 'confidence', 'sigma_db') else {}
    more = {'follow': True} if name == 'tracked' else more
    send(project, 'find_tones', **read, **more, **{name: FOUND[name]})
    held = project['Record'].steps[-1]['params'][name]
    assert held != param.default
    assert {each['Object'] for each in listed(project, 'lift_tones', name)} == {'Run 1', 'Run 2'}
    classes = {} if name == 'classes' else {'classes': toned.CLASSES}
    kept = send(copy.deepcopy(project), 'lift_tones', **read, **classes)
    assert 'kept from step 1' in str(understood(kept))
    if name == 'classes':
        with pytest.raises(ProtocolError, match='a person says what each tone is'):
            send(project, 'lift_tones', **read, classes='')
        return
    send(project, 'lift_tones', **read, **classes, **{name: param.default})
    assert project['Record'].steps[-1]['params'][name] == param.default


def test_every_field_a_form_keeps_is_walked_here():
    walked = {*OTHER, *SCREENED, *FOUND}
    assert {each.name for each in (*shock.READ[2:], *shock.LIMITED_BY, *shock.FIND[1:])} <= walked
    assert set(screen.STATED) == set(SCREENED)
    assert {each.name for each in tones.FINDER} - {'source', 'more'} == set(FOUND)

