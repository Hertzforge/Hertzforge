"""An edit in place of what a derivation made: an agent names the derivation, a person's is
recorded there as done by hand, and an object no derivation made is edited as ever."""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import HARDWARE, Psd, TimeHistory
from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import content_hash
from hertzforge.service import acting, projects
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS, Connection, Service

OPS = {op.id: op for op in OPERATIONS}
SCALE = 'project.scale_specification'


def run(project, op_id, agent=None, **given):
    op = OPS[op_id]
    values = op.resolve(given, objects={name: projects.kind_of(obj)
                                        for name, obj in project.items()})
    return acting.running_as(agent, op.run, project, values)


def asked(project, op_id=None, agent=None, preview=False, method=None, **given):
    """An `op.run`, or another request, on a connection of its own with `project` open."""
    connection = Connection(Service(workers=1), None)
    connection.project = projects.OpenProject(project)
    connection.agent = None if agent is None else SimpleNamespace(name=agent)

    async def still(_op):
        return None

    connection.heartbeat = still
    try:
        if method is not None:
            return asyncio.run(connection._project_request(method, given))
        return asyncio.run(connection.project_op(
            {'op': op_id, 'params': given, **({'preview': True} if preview else {})}))
    finally:
        connection.service.close()


@pytest.fixture
def project():
    f = np.arange(20.0, 2001.0, 5.0)
    flight = Psd(f, [np.ones(f.size), 1.3 * np.ones(f.size)], response_dof=['1Z+'] * 2,
                 ordinate_dim='acceleration**2/frequency', ordinate_unit='(m/s**2)**2/Hz')
    flight.source = HARDWARE
    p = Project('Service')
    p.add('Flight', flight)
    run(p, 'project.new_environment', name='Life', title='Life')
    run(p, 'project.add_environment_event', event='Cruise', kind='random', duration_s=60.0)
    run(p, 'project.add_environment_source', event='Cruise', source='Flight',
        source_class='field')
    run(p, 'project.start_derivation', event='Cruise', name='Record')
    before = set(p)
    run(p, 'project.derive_specification', source='Flight', derivation='Record')
    (made,) = set(p) - before
    p.rename(made, 'Made')
    p.add('Loose', copy.deepcopy(p['Made']))
    return p


def test_an_agents_edit_of_a_product_names_the_derivation(project):
    was = content_hash(project['Made'])
    with pytest.raises(ProtocolError, match='made in Record') as refusal:
        asked(project, SCALE, 'helper', specification='Made', decibels=3.0)
    assert refusal.value.reason == 'needs_derivation'
    assert content_hash(project['Made']) == was and len(project['Record'].steps) == 1
    asked(project, SCALE, 'helper', specification='Made', decibels=3.0, derivation='Record')
    assert content_hash(project['Made']) != was
    step = project['Record'].steps[-1]
    assert step['operation'] == SCALE and not step.get('by_hand')


def test_naming_another_derivation_is_not_naming_its_own(project):
    run(project, 'project.start_derivation', event='Cruise', name='Other')
    with pytest.raises(ProtocolError, match='made in Record'):
        asked(project, SCALE, 'helper', specification='Made', decibels=3.0, derivation='Other')
    asked(project, SCALE, specification='Made', decibels=3.0, derivation='Other')
    assert project['Other'].steps[-1]['operation'] == SCALE
    assert project['Record'].steps[-1]['by_hand']


def test_a_persons_edit_is_a_hand_edit_that_makes_nothing_good(project):
    was = content_hash(project['Made'])
    asked(project, SCALE, specification='Made', decibels=3.0)
    record = project['Record']
    made, step = record.steps
    assert step['by_hand'] and step['recorded_by'] == {'by': 'person'}
    assert (step['operation'], step['stage']) == ('Scale Specification', made['stage'])
    assert step['params']['decibels'] == 3.0
    assert [(e['name'], e['sha256']) for e in step['reads']] == [('Made', was)]
    assert step['produced'][0]['sha256'] == content_hash(project['Made'])
    (found,) = [each for each in open_findings(project, record, project['Life'])
                if 'recorded by hand' in each.finding]
    assert found.step == 0


def test_an_edit_that_changes_nothing_and_a_preview_leave_no_step(project):
    t = np.arange(4096) / 1024.0
    project.add('Ride', TimeHistory(t, [np.sin(300.0 * t)], response_dof=['1Z+'],
                                    ordinate_unit='m/s**2'))
    project.append_step('Record', 'screen', 'Cut by hand', {}, {}, [], ['Ride'], by_hand=True,
                        recorded_by='person')
    band = {'source': 'Ride', 'kind': 'low-pass', 'high': 100.0}
    was = content_hash(project['Ride'])
    asked(project, 'project.set_filter', preview=True, **band)
    assert len(project['Record'].steps) == 2 and content_hash(project['Ride']) == was
    asked(project, 'project.set_filter', keep=True, **band)
    assert [step['operation'] for step in project['Record'].steps[2:]] == ['Filter']
    assert project['Record'].steps[-1]['stage'] == 'screen'
    asked(project, 'project.set_filter', keep=True, **band)
    assert len(project['Record'].steps) == 3, 'set as it was already'


def test_an_object_no_derivation_made_is_edited_as_ever(project):
    for agent, by in ((None, 3.0), ('helper', -1.0)):
        was = content_hash(project['Loose'])
        asked(project, SCALE, agent, specification='Loose', decibels=by)
        assert content_hash(project['Loose']) != was
    assert len(project['Record'].steps) == 1


def test_a_frozen_derivation_takes_no_step_and_no_agents_edit(project):
    run(project, 'project.scale_specification', specification='Made', decibels=1.0,
        derivation='Record')
    project['Record']._seal = 64 * '0'
    assert project['Record'].frozen
    with pytest.raises(ProtocolError, match='takes no more steps') as refusal:
        asked(project, SCALE, 'helper', specification='Made', decibels=3.0)
    assert refusal.value.reason == 'person_only'
    asked(project, SCALE, specification='Made', decibels=3.0)
    assert len(project['Record'].steps) == 2


def test_a_change_no_operation_makes_is_held_to_the_same(project):
    with pytest.raises(ProtocolError, match='made in Record'):
        asked(project, agent='helper', method='project.refresh', names=['Made'])


def test_an_agent_removes_no_derivation_record(project):
    with pytest.raises(ProtocolError, match="person's act"):
        asked(project, agent='helper', method='project.remove', names=['Record'])
    asked(project, method='project.remove', names=['Made'])
    assert 'Made' not in project and len(project['Record'].steps) == 1
